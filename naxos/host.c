// Optional host library, loaded explicitly through the normal FFI.
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <time.h>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <direct.h>
#define getcwd _getcwd
#define API __declspec(dllexport)
#else
#include <unistd.h>
#include <arpa/inet.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <netdb.h>
#define API
#endif

// Output is read synchronously by the wrapper on the same thread.
enum { LIMIT = 65536 };
static _Thread_local unsigned char buffer[LIMIT];
static _Thread_local int64_t available;

static int64_t publish(int64_t n) {
    available = n >= 0 && n <= LIMIT ? n : -1;
    return available;
}
API int64_t ffi_nx_byte(int64_t i) {
    return i >= 0 && i < available ? buffer[i] : -1;
}

static char *copy_text(const unsigned char *s, int64_t n) {
    if (n < 0 || n >= LIMIT || memchr(s, 0, n)) return NULL;
    char *copy = malloc(n+1);
    if (copy) { memcpy(copy, s, n); copy[n] = 0; }
    return copy;
}
API int64_t ffi_nx_env(const unsigned char *s, int64_t n) {
    char *key = copy_text(s,n);
    if (!key) return -1;
    const char *v = getenv(key);
    free(key);
    if (!v || strlen(v) > LIMIT) return -1;
    size_t size = strlen(v);
    memcpy(buffer, v, size);
    return publish(size);
}
API int64_t ffi_nx_cwd(void) {
    if (!getcwd((char *)buffer, LIMIT)) return -1;
    return publish(strlen((char *)buffer));
}
API int64_t ffi_nx_time(int32_t monotonic) {
#ifdef _WIN32
    if (monotonic) return GetTickCount64();
    FILETIME ft;
    GetSystemTimeAsFileTime(&ft);
    ULARGE_INTEGER t;
    t.LowPart = ft.dwLowDateTime;
    t.HighPart = ft.dwHighDateTime;
    return (int64_t)(t.QuadPart / 10000) - 11644473600000LL;
#else
    struct timespec t;
    if (clock_gettime(monotonic ? CLOCK_MONOTONIC : CLOCK_REALTIME, &t)) return -1;
    return (int64_t)t.tv_sec*1000 + t.tv_nsec/1000000;
#endif
}
API int32_t ffi_nx_sleep(int64_t ms) {
    if (ms < 0 || ms > 2147483647) return 0;
#ifdef _WIN32
    Sleep((DWORD)ms);
#else
    struct timespec t = {ms/1000, (ms%1000)*1000000};
    while (nanosleep(&t, &t)) if (errno != EINTR) return 0;
#endif
    return 1;
}

#include <sys/stat.h>
#include <dirent.h>
#ifdef _WIN32
#define fseeko _fseeki64
#define ftello _ftelli64
#define make_dir(p) _mkdir(p)
#define remove_dir _rmdir
#else
#define make_dir(p) mkdir(p,0777)
#define remove_dir rmdir
#endif

// Generation-tagged handles prevent use after close, even if a slot is reused.
enum { SLOTS = 64 };
typedef struct { FILE *file; int64_t id; } Stream;
static _Thread_local Stream streams[SLOTS];
static _Thread_local int64_t next_id = SLOTS;
static FILE *stream(int64_t id) {
    if (id < SLOTS) return NULL;
    Stream s = streams[id%SLOTS];
    return s.id == id ? s.file : NULL;
}
API int64_t ffi_nx_open(const unsigned char *s, int64_t n, int64_t mode) {
    static const char *modes[] = {"rb", "wb", "ab", "r+b"};
    if (mode<0 || mode>3) return -1;
    for (int i=0; i<SLOTS; ++i) {
        int64_t id = next_id++;
        Stream *slot = streams + id%SLOTS;
        if (slot->file) continue;
        char *path = copy_text(s,n);
        if (!path) return -1;
        FILE *f = fopen(path,modes[mode]);
        free(path);
        if (!f) return -1;
        *slot = (Stream){f,id};
        return id;
    }
    return -1;
}
API int32_t ffi_nx_close(int64_t id) {
    FILE *f = stream(id);
    if (!f) return 0;
    streams[id%SLOTS].file = NULL;
    return fclose(f)==0;
}
API int64_t ffi_nx_read(int64_t id, int64_t count) {
    FILE *f = stream(id);
    if (!f || count<0 || count>LIMIT) return -1;
    int64_t n = fread(buffer,1,count,f);
    return publish(ferror(f) ? -1 : n);
}
API int32_t ffi_nx_write(int64_t id, const unsigned char *s, int64_t n) {
    FILE *f = stream(id);
    return f && n>=0 && fwrite(s,1,n,f)==(size_t)n;
}
API int32_t ffi_nx_seek(int64_t id, int64_t offset) {
    FILE *f = stream(id);
    return f && offset>=0 && fseeko(f,offset,SEEK_SET)==0;
}
API int64_t ffi_nx_tell(int64_t id) {
    FILE *f = stream(id);
    return f ? ftello(f) : -1;
}
API int32_t ffi_nx_flush(int64_t id) {
    FILE *f = stream(id);
    return f && !fflush(f);
}
API int64_t ffi_nx_path(const unsigned char *s, int64_t n, int64_t action) {
    char *path = copy_text(s,n);
    if (!path) return -1;
    int64_t result = -1;
    struct stat info;
    if (action==0) result = make_dir(path);
    if (action==1) result = remove_dir(path);
    if (action==2) result = unlink(path);
    if (action==3 && !stat(path,&info)) result = info.st_size;
    if (action==4 && !stat(path,&info)) result = S_ISDIR(info.st_mode);
    if (action==5 && !stat(path,&info)) result = info.st_mtime;
    if (action==6) {
        DIR *d = opendir(path);
        if (d) {
            int64_t used = 0;
            for (;;) {
                errno = 0;
                struct dirent *item = readdir(d);
                if (!item) { if (!errno) result=publish(used); break; }
                const char *name = item->d_name;
                if (!strcmp(name,".") || !strcmp(name,"..")) continue;
                int64_t size = strlen(name)+1;
                if (size > LIMIT-used) break;
                memcpy(buffer+used,name,size);
                used += size;
            }
            closedir(d);
        }
    }
    free(path);
    return result;
}
API int32_t ffi_nx_rename(const unsigned char *s, int64_t n, const unsigned char *t, int64_t m) {
    char *from = copy_text(s,n), *to = copy_text(t,m);
    int ok = from && to && !rename(from,to);
    free(from);
    free(to);
    return ok;
}

#ifdef _WIN32
typedef SOCKET Socket;
#define BAD INVALID_SOCKET
#define drop closesocket
#define INTERRUPTED (WSAGetLastError()==WSAEINTR)
static int network(void) {
    static _Thread_local int ready;
    WSADATA data;
    if (!ready) ready = WSAStartup(MAKEWORD(2,2), &data)==0;
    return ready;
}
#else
typedef int Socket;
#define BAD (-1)
#define drop close
#define INTERRUPTED (errno==EINTR)
static int network(void) { return 1; }
#endif
#ifndef MSG_NOSIGNAL
#define MSG_NOSIGNAL 0
#endif

typedef struct { int64_t id; Socket fd; } Endpoint;
static _Thread_local Endpoint endpoints[SLOTS];
static _Thread_local int64_t next_socket = SLOTS;
static Socket endpoint(int64_t id) {
    if (id<SLOTS) return BAD;
    Endpoint entry = endpoints[id%SLOTS];
    return entry.id==id ? entry.fd : BAD;
}
static int64_t keep_socket(Socket fd) {
    if (fd==BAD) return -1;
    for (int i=0; i<SLOTS; ++i) {
        int64_t id = next_socket++;
        if (!endpoints[id%SLOTS].id) {
            endpoints[id%SLOTS] = (Endpoint){id,fd};
            return id;
        }
    }
    drop(fd);
    return -1;
}
API int32_t ffi_nx_shutdown(int64_t id) {
    Socket fd=endpoint(id);
    if (fd==BAD) return 0;
    endpoints[id%SLOTS].id=0;
    return drop(fd)==0;
}
API int64_t ffi_nx_listen(int64_t port) {
    if (port<0 || port>65535 || !network()) return -1;
    Socket fd=socket(AF_INET,SOCK_STREAM,0);
    if (fd==BAD) return -1;
    struct sockaddr_in addr={0};
    addr.sin_family=AF_INET;
    addr.sin_addr.s_addr=htonl(INADDR_LOOPBACK);
    addr.sin_port=htons((uint16_t)port);
    if (bind(fd,(struct sockaddr *)&addr,sizeof(addr)) || listen(fd,16)) {
        drop(fd);
        return -1;
    }
    return keep_socket(fd);
}
API int64_t ffi_nx_port(int64_t id) {
    Socket fd=endpoint(id);
    struct sockaddr_in addr;
    socklen_t len=sizeof(addr);
    if (fd==BAD || getsockname(fd,(struct sockaddr *)&addr,&len)) return -1;
    return ntohs(addr.sin_port);
}
API int64_t ffi_nx_accept(int64_t id) {
    Socket fd=endpoint(id);
    return fd==BAD ? -1 : keep_socket(accept(fd,NULL,NULL));
}
API int64_t ffi_nx_connect(const unsigned char *host, int64_t n, int64_t port) {
    if (port<1 || port>65535 || !network()) return -1;
    char service[8];
    snprintf(service,sizeof(service),"%d",(int)port);
    char *name=copy_text(host,n);
    if (!name) return -1;
    struct addrinfo hints={0}, *list=NULL;
    hints.ai_socktype=SOCK_STREAM;
    int rc=getaddrinfo(name,service,&hints,&list);
    free(name);
    if (rc) return -1;
    Socket fd=BAD;
    for (struct addrinfo *a=list; a; a=a->ai_next) {
        fd=socket(a->ai_family,a->ai_socktype,a->ai_protocol);
        if (fd==BAD) continue;
        if (!connect(fd,a->ai_addr,a->ai_addrlen)) break;
        drop(fd);
        fd=BAD;
    }
    freeaddrinfo(list);
    return keep_socket(fd);
}
API int32_t ffi_nx_timeout(int64_t id, int64_t ms) {
    Socket fd=endpoint(id);
    if (fd==BAD || ms<1 || ms>2147483647) return 0;
#ifdef _WIN32
    DWORD t=(DWORD)ms;
#else
    struct timeval t={ms/1000, (ms%1000)*1000};
#endif
    return !setsockopt(fd,SOL_SOCKET,SO_RCVTIMEO,(const char *)&t,sizeof(t)) &&
           !setsockopt(fd,SOL_SOCKET,SO_SNDTIMEO,(const char *)&t,sizeof(t));
}
API int64_t ffi_nx_receive(int64_t id, int64_t max) {
    Socket fd=endpoint(id);
    if (fd==BAD || max<=0 || max>LIMIT) return -1;
    int n;
    do { n=recv(fd,(char *)buffer,(int)max,0); }
    while (n<0 && INTERRUPTED);
    return publish(n);
}
API int32_t ffi_nx_send(int64_t id, const unsigned char *s, int64_t size) {
    Socket fd=endpoint(id);
    if (fd==BAD) return 0;
    while (size>0) {
        int n=send(fd,(const char *)s,(int)(size>LIMIT ? LIMIT : size),MSG_NOSIGNAL);
        if (n<0 && INTERRUPTED) continue;
        if (n<=0) return 0;
        s+=n;
        size-=n;
    }
    return 1;
}
