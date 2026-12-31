; Native support shared by AOT and ORC. The Python backend supplies the
; platform-specific file descriptor adapters. All lengths count bytes.
declare i64 @nx_os_read(i32, ptr, i64)
declare i64 @nx_os_write(i32, ptr, i64)
declare ptr @calloc(i64, i64)
declare ptr @malloc(i64)
declare void @free(ptr)
declare void @llvm.memcpy.p0.p0.i64(ptr, ptr, i64, i1 immarg)

; Non-moving mark/sweep. Every object header stores the list link,
; charged size, scan flag, mark bit and a worklist link. Only 8 bytes of
; the header count towards the language's logical allocation budget.
%block = type { ptr, i64, i1, i1, ptr }
%frame = type { ptr, i64, [0 x ptr] }
@head = internal global ptr null
@used = internal global i64 0
@roots = internal global ptr null
@grey = internal global ptr null

define void @nx_enter(ptr %frame, i64 %count) {
  %prev = load ptr, ptr @roots
  store ptr %prev, ptr %frame
  %np = getelementptr %frame, ptr %frame, i32 0, i32 1
  store i64 %count, ptr %np
  store ptr %frame, ptr @roots
  ret void
}

define void @nx_leave() {
  %frame = load ptr, ptr @roots
  %prev = load ptr, ptr %frame
  store ptr %prev, ptr @roots
  ret void
}

define internal void @nx_mark(ptr %payload) {
entry:
  %null = icmp eq ptr %payload, null
  br i1 %null, label %done, label %test
test:
  %p = getelementptr %block, ptr %payload, i64 -1
  %bit = getelementptr %block, ptr %p, i32 0, i32 3
  %seen = load i1, ptr %bit
  br i1 %seen, label %done, label %mark
mark:
  store i1 true, ptr %bit
  %sp = getelementptr %block, ptr %p, i32 0, i32 2
  %scan = load i1, ptr %sp
  br i1 %scan, label %enqueue, label %done
enqueue:
  %next = getelementptr %block, ptr %p, i32 0, i32 4
  %old = load ptr, ptr @grey
  store ptr %old, ptr %next
  store ptr %p, ptr @grey
  br label %done
done:
  ret void
}

define void @nx_collect() {
entry:
  %first = load ptr, ptr @roots
  br label %frames
frames:
  %f = phi ptr [ %first, %entry ], [ %prev, %parent ]
  %end = icmp eq ptr %f, null
  br i1 %end, label %trace, label %start
start:
  %np = getelementptr %frame, ptr %f, i32 0, i32 1
  %n = load i64, ptr %np
  br label %roots
roots:
  %i = phi i64 [ 0, %start ], [ %next, %root ]
  %last = icmp eq i64 %i, %n
  br i1 %last, label %parent, label %root
root:
  %addr = getelementptr %frame, ptr %f, i32 0, i32 2, i64 %i
  %owner = load ptr, ptr %addr
  call void @nx_mark(ptr %owner)
  %next = add i64 %i, 1
  br label %roots
parent:
  %prev = load ptr, ptr %f
  br label %frames
trace:
  %p = load ptr, ptr @grey
  %empty = icmp eq ptr %p, null
  br i1 %empty, label %sweep, label %scan
scan:
  %link = getelementptr %block, ptr %p, i32 0, i32 4
  %rest = load ptr, ptr %link
  store ptr %rest, ptr @grey
  %sizep = getelementptr %block, ptr %p, i32 0, i32 1
  %size = load i64, ptr %sizep
  %base = getelementptr %block, ptr %p, i64 1
  br label %slots
slots:
  ; Every scanned slot has one owner pointer at byte 16.
  %off = phi i64 [ 16, %scan ], [ %inc, %slot ]
  %done = icmp uge i64 %off, %size
  br i1 %done, label %trace, label %slot
slot:
  %at = getelementptr i8, ptr %base, i64 %off
  %child = load ptr, ptr %at
  call void @nx_mark(ptr %child)
  %inc = add i64 %off, 24
  br label %slots
sweep:
  br label %loop
loop:
  %cursor = phi ptr [ @head, %sweep ], [ %cursor, %discard ], [ %obj, %keep ]
  %obj = load ptr, ptr %cursor
  %finished = icmp eq ptr %obj, null
  br i1 %finished, label %exit, label %test
test:
  %bit = getelementptr %block, ptr %obj, i32 0, i32 3
  %live = load i1, ptr %bit
  br i1 %live, label %keep, label %discard
keep:
  store i1 false, ptr %bit
  br label %loop
discard:
  %pred = load ptr, ptr %obj
  store ptr %pred, ptr %cursor
  %bytesp = getelementptr %block, ptr %obj, i32 0, i32 1
  %bytes = load i64, ptr %bytesp
  %total = load i64, ptr @used
  %left = sub i64 %total, %bytes
  store i64 %left, ptr @used
  call void @free(ptr %obj)
  br label %loop
exit:
  ret void
}

define ptr @nx_alloc(i64 %size, i64 %limit, i1 %scan) {
entry:
  %before = load i64, ptr @used
  %charge = add i64 %size, 8
  %request = add i64 %before, %charge
  %full = icmp ugt i64 %request, %limit
  br i1 %full, label %collect, label %allocate
collect:
  call void @nx_collect()
  %after = load i64, ptr @used
  %retry = add i64 %after, %charge
  %oom = icmp ugt i64 %retry, %limit
  br i1 %oom, label %fail, label %allocate
allocate:
  %next = phi i64 [ %request, %entry ], [ %retry, %collect ]
  %bytes = add i64 %size, 32
  %block = call ptr @calloc(i64 1, i64 %bytes)
  %bad = icmp eq ptr %block, null
  br i1 %bad, label %fail, label %record
record:
  %old = load ptr, ptr @head
  store ptr %old, ptr %block
  store ptr %block, ptr @head
  %sizep = getelementptr %block, ptr %block, i32 0, i32 1
  store i64 %charge, ptr %sizep
  %sp = getelementptr %block, ptr %block, i32 0, i32 2
  store i1 %scan, ptr %sp
  store i64 %next, ptr @used
  %payload = getelementptr %block, ptr %block, i64 1
  ret ptr %payload
fail:
  ret ptr null
}

define void @nx_release() {
  call void @nx_collect()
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
  %block = call ptr @nx_alloc(i64 %next, i64 %heap_limit, i1 false)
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

; Vectors and maps share a stable {capacity, length, buffer} header.
; Each slot holds a 16-byte payload and a GC owner pointer. A map entry
; occupies two slots (key then value). Keys are compared by byte content.
declare i32 @memcmp(ptr, ptr, i64)

; A map buffer ends in one 24-byte metadata slot per entry. The first
; two words hold bucket heads and collision links (index + 1). Keep
; the GC owner word zero, exactly as in an integer slot.
define internal ptr @nx_bucket(ptr %obj, ptr %key, i64 %len) {
entry:
  %cap = load i64, ptr %obj
  %mask = sub i64 %cap, 1
  %bp = getelementptr i64, ptr %obj, i64 2
  %buf = load ptr, ptr %bp
  br label %loop
loop:
  %i = phi i64 [0, %entry], [%next, %step]
  %hash = phi i64 [1469598103934665603, %entry], [%h, %step]
  %end = icmp eq i64 %i, %len
  br i1 %end, label %done, label %step
step:
  %p = getelementptr i8, ptr %key, i64 %i
  %c = load i8, ptr %p
  %v = zext i8 %c to i64
  %x = xor i64 %hash, %v
  %h = mul i64 %x, 1099511628211
  %next = add i64 %i, 1
  br label %loop
done:
  %index = and i64 %hash, %mask
  %start = mul i64 %cap, 48
  %delta = mul i64 %index, 24
  %offset = add i64 %start, %delta
  %bucket = getelementptr i8, ptr %buf, i64 %offset
  ret ptr %bucket
}

define internal ptr @nx_link_slot(ptr %obj, i64 %i) {
  %cap = load i64, ptr %obj
  %bp = getelementptr i64, ptr %obj, i64 2
  %buf = load ptr, ptr %bp
  %start = mul i64 %cap, 48
  %delta = mul i64 %i, 24
  %offset = add i64 %start, %delta
  %slot = getelementptr i8, ptr %buf, i64 %offset
  %link = getelementptr i64, ptr %slot, i64 1
  ret ptr %link
}

define void @nx_index(ptr %obj, i64 %i) {
  %bp = getelementptr i64, ptr %obj, i64 2
  %buf = load ptr, ptr %bp
  %offset = mul i64 %i, 48
  %slot = getelementptr i8, ptr %buf, i64 %offset
  %lp = getelementptr i64, ptr %slot, i64 1
  %key = load ptr, ptr %slot
  %len = load i64, ptr %lp
  %bucket = call ptr @nx_bucket(ptr %obj, ptr %key, i64 %len)
  %old = load i64, ptr %bucket
  %link = call ptr @nx_link_slot(ptr %obj, i64 %i)
  store i64 %old, ptr %link
  %value = add i64 %i, 1
  store i64 %value, ptr %bucket
  ret void
}

declare void @llvm.memset.p0.i64(ptr, i8, i64, i1 immarg)
declare void @llvm.memmove.p0.p0.i64(ptr, ptr, i64, i1 immarg)

define internal void @nx_reindex(ptr %obj, i64 %count) {
entry:
  %cap = load i64, ptr %obj
  %bp = getelementptr i64, ptr %obj, i64 2
  %buf = load ptr, ptr %bp
  %offset = mul i64 %cap, 48
  %size = mul i64 %cap, 24
  %p = getelementptr i8, ptr %buf, i64 %offset
  call void @llvm.memset.p0.i64(ptr %p, i8 0, i64 %size, i1 false)
  br label %loop
loop:
  %i = phi i64 [0, %entry], [%next, %step]
  %end = icmp eq i64 %i, %count
  br i1 %end, label %done, label %step
step:
  call void @nx_index(ptr %obj, i64 %i)
  %next = add i64 %i, 1
  br label %loop
done:
  ret void
}

define i64 @nx_find(ptr %obj, ptr %key, i64 %len) {
entry:
  %bp = getelementptr i64, ptr %obj, i64 2
  %buf = load ptr, ptr %bp
  %np = getelementptr i64, ptr %obj, i64 1
  %n = load i64, ptr %np
  %empty = icmp eq i64 %n, 0
  br i1 %empty, label %missing, label %start
start:
  %bucket = call ptr @nx_bucket(ptr %obj, ptr %key, i64 %len)
  br label %loop
loop:
  %p = phi ptr [ %bucket, %start ], [ %link, %advance ]
  %id = load i64, ptr %p
  %end = icmp eq i64 %id, 0
  br i1 %end, label %missing, label %check
check:
  %i = sub i64 %id, 1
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
  %link = call ptr @nx_link_slot(ptr %obj, i64 %i)
  br label %loop
done:
  ret i64 %i
missing:
  ret i64 %n
}

define i1 @nx_remove(ptr %obj, ptr %key, i64 %len) {
entry:
  %i = call i64 @nx_find(ptr %obj, ptr %key, i64 %len)
  %np = getelementptr i64, ptr %obj, i64 1
  %n = load i64, ptr %np
  %found = icmp ult i64 %i, %n
  br i1 %found, label %remove, label %end
remove:
  %bp = getelementptr i64, ptr %obj, i64 2
  %buf = load ptr, ptr %bp
  %last = sub i64 %n, 1
  %offset = mul i64 %i, 48
  %dst = getelementptr i8, ptr %buf, i64 %offset
  %src = getelementptr i8, ptr %dst, i64 48
  %count = sub i64 %last, %i
  %bytes = mul i64 %count, 48
  call void @llvm.memmove.p0.p0.i64(ptr %dst, ptr %src, i64 %bytes, i1 false)
  %p = getelementptr i8, ptr %dst, i64 %bytes
  call void @llvm.memset.p0.i64(ptr %p, i8 0, i64 48, i1 false)
  store i64 %last, ptr %np
  call void @nx_reindex(ptr %obj, i64 %last)
  br label %end
end:
  ret i1 %found
}

; Return the address of a new entry or null on allocation failure.
define ptr @nx_append(ptr %obj, i64 %stride, i64 %limit) {
entry:
  %bp = getelementptr i64, ptr %obj, i64 2
  %buf = load ptr, ptr %bp
  %np = getelementptr i64, ptr %obj, i64 1
  %cp = getelementptr i64, ptr %obj, i64 0
  %n = load i64, ptr %np
  %cap = load i64, ptr %cp
  %full = icmp eq i64 %n, %cap
  %used = mul i64 %n, %stride
  br i1 %full, label %grow, label %append
grow:
  %empty = icmp eq i64 %cap, 0
  %double = mul i64 %cap, 2
  %newcap = select i1 %empty, i64 4, i64 %double
  %map = icmp eq i64 %stride, 48
  %width = select i1 %map, i64 72, i64 %stride
  %bytes = mul i64 %newcap, %width
  %new = call ptr @nx_alloc(i64 %bytes, i64 %limit, i1 true)
  %oom = icmp eq ptr %new, null
  br i1 %oom, label %fail, label %copy
copy:
  call void @llvm.memcpy.p0.p0.i64(ptr %new, ptr %buf, i64 %used, i1 false)
  store ptr %new, ptr %bp
  store i64 %newcap, ptr %cp
  br i1 %map, label %rehash, label %append
rehash:
  call void @nx_reindex(ptr %obj, i64 %n)
  br label %append
append:
  %base = phi ptr [ %buf, %entry ], [ %new, %copy ], [ %new, %rehash ]
  %next = add i64 %n, 1
  store i64 %next, ptr %np
  %addr = getelementptr i8, ptr %base, i64 %used
  ret ptr %addr
fail:
  ret ptr null
}

declare ptr @fopen(ptr, ptr)
declare i32 @fclose(ptr)
declare i32 @ferror(ptr)
declare i64 @fread(ptr, i64, i64, ptr)
declare i64 @fwrite(ptr, i64, i64, ptr)
declare ptr @memchr(ptr, i32, i64)

; Paths may be slices and need not have a terminating NUL.
define ptr @nx_open(ptr %path, i64 %len, ptr %mode) {
entry:
  %nul = call ptr @memchr(ptr %path, i32 0, i64 %len)
  %valid = icmp eq ptr %nul, null
  br i1 %valid, label %alloc, label %fail
alloc:
  %size = add i64 %len, 1
  %name = call ptr @calloc(i64 1, i64 %size)
  %oom = icmp eq ptr %name, null
  br i1 %oom, label %fail, label %open
open:
  call void @llvm.memcpy.p0.p0.i64(ptr %name, ptr %path, i64 %len, i1 false)
  %f = call ptr @fopen(ptr %name, ptr %mode)
  call void @free(ptr %name)
  ret ptr %f
fail:
  ret ptr null
}

define {ptr, i64} @nx_file_read(ptr %f, i64 %limit, i64 %heap) {
entry:
  %cap = add i64 %limit, 1
  %tmp = call ptr @malloc(i64 %cap)
  %null = icmp eq ptr %tmp, null
  br i1 %null, label %oom, label %read
read:
  %n = call i64 @fread(ptr %tmp, i64 1, i64 %cap, ptr %f)
  %err = call i32 @ferror(ptr %f)
  %close = call i32 @fclose(ptr %f)
  %status = or i32 %err, %close
  %bad = icmp ne i32 %status, 0
  br i1 %bad, label %error, label %allocate
allocate:
  %overflow = icmp ugt i64 %n, %limit
  br i1 %overflow, label %release, label %alloc
alloc:
  %block = call ptr @nx_alloc(i64 %n, i64 %heap, i1 false)
  %failed = icmp eq ptr %block, null
  br i1 %failed, label %release, label %copy
copy:
  call void @llvm.memcpy.p0.p0.i64(ptr %block, ptr %tmp, i64 %n, i1 false)
  br label %release
release:
  %addr = phi ptr [ null, %allocate ], [ null, %alloc ], [ %block, %copy ]
  call void @free(ptr %tmp)
  %pair = insertvalue {ptr, i64} undef, ptr %addr, 0
  %result = insertvalue {ptr, i64} %pair, i64 %n, 1
  ret {ptr, i64} %result
error:
  call void @free(ptr %tmp)
  ret {ptr, i64} {ptr null, i64 -1}
oom:
  call i32 @fclose(ptr %f)
  ret {ptr, i64} zeroinitializer
}

; Count leading bytes of UTF-8 code points.
define i64 @nx_runes(ptr %s, i64 %n) {
entry:
  br label %test
test:
  %i = phi i64 [0, %entry], [%next, %body]
  %count = phi i64 [0, %entry], [%sum, %body]
  %end = icmp eq i64 %i, %n
  br i1 %end, label %done, label %body
body:
  %p = getelementptr i8, ptr %s, i64 %i
  %byte = load i8, ptr %p
  %high = and i8 %byte, -64
  %first = icmp ne i8 %high, -128
  %delta = zext i1 %first to i64
  %sum = add i64 %count, %delta
  %next = add i64 %i, 1
  br label %test
done:
  ret i64 %count
}

define i64 @nx_udecimal(ptr %buffer, i64 %value) {
entry:
  %neg = icmp ne i64 0, 0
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
