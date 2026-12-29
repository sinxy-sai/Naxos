; Native support shared by AOT and ORC. The Python backend supplies the
; platform-specific file descriptor adapters. All lengths count bytes.
declare i64 @nx_os_read(i32, ptr, i64)
declare i64 @nx_os_write(i32, ptr, i64)
declare ptr @calloc(i64, i64)
declare ptr @malloc(i64)
declare void @free(ptr)
declare void @llvm.memcpy.p0.p0.i64(ptr, ptr, i64, i1 immarg)

; An arena lives for one invocation of main. Each allocation starts with
; the previous allocation's address, so slices can safely outlive a call.
@head = internal global ptr null
@used = internal global i64 0

define ptr @nx_alloc(i64 %size, i64 %limit) {
entry:
  %total = load i64, ptr @used
  %left = sub i64 %limit, %total
  %available = sub i64 %left, 8
  %no_header = icmp ult i64 %left, 8
  %too_big = icmp ugt i64 %size, %available
  %full = or i1 %too_big, %no_header
  br i1 %full, label %fail, label %allocate

allocate:
  %bytes = add i64 %size, 8
  %block = call ptr @calloc(i64 1, i64 %bytes)
  %bad = icmp eq ptr %block, null
  br i1 %bad, label %fail, label %record

record:
  %old = load ptr, ptr @head
  store ptr %old, ptr %block
  store ptr %block, ptr @head
  %next = add i64 %total, %bytes
  store i64 %next, ptr @used
  %payload = getelementptr i8, ptr %block, i64 8
  ret ptr %payload

fail:
  ret ptr null
}

define void @nx_release() {
entry:
  %first = load ptr, ptr @head
  br label %loop
loop:
  %p = phi ptr [ %first, %entry ], [ %prev, %release ]
  %empty = icmp eq ptr %p, null
  br i1 %empty, label %done, label %release
release:
  %prev = load ptr, ptr %p
  call void @free(ptr %p)
  br label %loop
done:
  store ptr null, ptr @head
  store i64 0, ptr @used
  ret void
}

; Write decimal digits backwards into a 20-byte buffer. Unsigned division
; handles the magnitude of INT64_MIN. Return the first occupied offset.
define i64 @nx_decimal(ptr %buffer, i64 %value) {
entry:
  %neg = icmp slt i64 %value, 0
  %abs = sub i64 0, %value
  %magnitude = select i1 %neg, i64 %abs, i64 %value
  br label %loop
loop:
  %n = phi i64 [ %magnitude, %entry ], [ %q, %loop ]
  %end = phi i64 [ 20, %entry ], [ %start, %loop ]
  %start = sub i64 %end, 1
  %digit = urem i64 %n, 10
  %d = trunc i64 %digit to i8
  %ascii = add i8 %d, 48
  %p = getelementptr i8, ptr %buffer, i64 %start
  store i8 %ascii, ptr %p
  %q = udiv i64 %n, 10
  %done = icmp eq i64 %q, 0
  br i1 %done, label %sign, label %loop
sign:
  br i1 %neg, label %minus, label %positive
minus:
  %first = sub i64 %start, 1
  %m = getelementptr i8, ptr %buffer, i64 %first
  store i8 45, ptr %m
  ret i64 %first
positive:
  ret i64 %start
}

define i1 @nx_write(i32 %fd, ptr %data, i64 %len) {
entry:
  br label %loop
loop:
  %off = phi i64 [ 0, %entry ], [ %next, %write ]
  %left = sub i64 %len, %off
  %finished = icmp eq i64 %left, 0
  br i1 %finished, label %done, label %write
write:
  %ptr = getelementptr i8, ptr %data, i64 %off
  %n = call i64 @nx_os_write(i32 %fd, ptr %ptr, i64 %left)
  %next = add i64 %off, %n
  %ok = icmp sgt i64 %n, 0
  br i1 %ok, label %loop, label %error
done:
  ret i1 true
error:
  ret i1 false
}

; Read through EOF, probing one extra byte to distinguish exact-limit input.
; A negative length signals an I/O error. A null result of valid size is OOM.
define {ptr, i64} @nx_read(i64 %limit, i64 %heap_limit) {
entry:
  %cap = add i64 %limit, 1
  %buf = call ptr @malloc(i64 %cap)
  %oom = icmp eq ptr %buf, null
  br i1 %oom, label %fail, label %loop
loop:
  %off = phi i64 [ 0, %entry ], [ %next, %progress ]
  %left = sub i64 %cap, %off
  %dest = getelementptr i8, ptr %buf, i64 %off
  %n = call i64 @nx_os_read(i32 0, ptr %dest, i64 %left)
  %bad = icmp slt i64 %n, 0
  br i1 %bad, label %error, label %progress
progress:
  %next = add i64 %off, %n
  %full = icmp eq i64 %next, %cap
  %eof = icmp eq i64 %n, 0
  %stop = or i1 %eof, %full
  br i1 %stop, label %allocate, label %loop
allocate:
  %block = call ptr @nx_alloc(i64 %next, i64 %heap_limit)
  %null = icmp eq ptr %block, null
  br i1 %null, label %release, label %copy
copy:
  call void @llvm.memcpy.p0.p0.i64(ptr %block, ptr %buf, i64 %next, i1 false)
  br label %release
release:
  call void @free(ptr %buf)
  %pair = insertvalue {ptr, i64} undef, ptr %block, 0
  %result = insertvalue {ptr, i64} %pair, i64 %next, 1
  ret {ptr, i64} %result
error:
  call void @free(ptr %buf)
  ret {ptr, i64} {ptr null, i64 -1}
fail:
  ret {ptr, i64} zeroinitializer
}

; Vectors and maps share a stable {buffer, length, capacity} header.
; Each slot holds a 16-byte payload and a reference flag. A map entry
; occupies two slots (key then value). Keys are compared by byte content.
declare i32 @memcmp(ptr, ptr, i64)

define i64 @nx_find(ptr %obj, ptr %key, i64 %len) {
entry:
  %buf = load ptr, ptr %obj
  %np = getelementptr i64, ptr %obj, i64 1
  %n = load i64, ptr %np
  br label %loop
loop:
  %i = phi i64 [ 0, %entry ], [ %next, %advance ]
  %end = icmp eq i64 %i, %n
  br i1 %end, label %done, label %check
check:
  %offset = mul i64 %i, 48
  %slot = getelementptr i8, ptr %buf, i64 %offset
  %lp = getelementptr i64, ptr %slot, i64 1
  %l = load i64, ptr %lp
  %same = icmp eq i64 %len, %l
  br i1 %same, label %compare, label %advance
compare:
  %s = load ptr, ptr %slot
  %cmp = call i32 @memcmp(ptr %s, ptr %key, i64 %len)
  %eq = icmp eq i32 %cmp, 0
  br i1 %eq, label %done, label %advance
advance:
  %next = add i64 %i, 1
  br label %loop
done:
  ret i64 %i
}

; Return the address of a new entry or null on allocation failure.
define ptr @nx_append(ptr %obj, i64 %stride, i64 %limit) {
entry:
  %buf = load ptr, ptr %obj
  %np = getelementptr i64, ptr %obj, i64 1
  %cp = getelementptr i64, ptr %obj, i64 2
  %n = load i64, ptr %np
  %cap = load i64, ptr %cp
  %full = icmp eq i64 %n, %cap
  %used = mul i64 %n, %stride
  br i1 %full, label %grow, label %append
grow:
  %empty = icmp eq i64 %cap, 0
  %double = mul i64 %cap, 2
  %newcap = select i1 %empty, i64 4, i64 %double
  %bytes = mul i64 %newcap, %stride
  %new = call ptr @nx_alloc(i64 %bytes, i64 %limit)
  %oom = icmp eq ptr %new, null
  br i1 %oom, label %fail, label %copy
copy:
  call void @llvm.memcpy.p0.p0.i64(ptr %new, ptr %buf, i64 %used, i1 false)
  store ptr %new, ptr %obj
  store i64 %newcap, ptr %cp
  br label %append
append:
  %base = phi ptr [ %buf, %entry ], [ %new, %copy ]
  %next = add i64 %n, 1
  store i64 %next, ptr %np
  %addr = getelementptr i8, ptr %base, i64 %used
  ret ptr %addr
fail:
  ret ptr null
}
