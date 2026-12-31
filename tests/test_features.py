"""Exercise each extension in the Python and independent Naxos frontends."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from naxos.compiler import compile_source
from naxos.lexer import Diagnostic
from tests.test_backends import invoke, MODES
from tests.test_bootstrap import COMPILER, HOST_SUPPORTED, decode, run_vm


class FeatureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(tmp.name)
        cls.src = cls.folder / "feature.nax"
        cls.seed = cls.folder / "compiler.exe"
        subprocess.run([sys.executable, "-m", "naxos", "build", COMPILER, "-O1", "-o", cls.seed],
                       check=True, stdout=subprocess.PIPE, timeout=180)

    def compare(self, source, expected):
        self.src.write_text(source, "utf-8", newline="\n")
        for mode in MODES:
            with self.subTest(mode=mode):
                self.assertEqual(invoke("run", self.src, "--mode", mode), (0, expected, b""))
        rows = subprocess.check_output([self.seed, "bytecode", self.src], timeout=20)
        self.assertEqual(run_vm(decode(rows)), (0, expected, b""))
        if HOST_SUPPORTED:
            exe = self.folder / "native"
            subprocess.run(["sh", "bootstrap/build.sh", self.seed, self.src, exe], check=True, timeout=60)
            self.assertEqual(subprocess.check_output([exe], timeout=10), expected)

    def reject(self, *sources):
        for source in sources:
            with self.subTest(source=source):
                with self.assertRaises(Diagnostic):
                    compile_source(source)
                self.src.write_text(source, "utf-8")
                proc = subprocess.run([self.seed, "check", self.src], capture_output=True, timeout=10)
                self.assertEqual((proc.returncode, proc.stderr), (1, b""))
                self.assertIn(b"error:", proc.stdout)

    def test_nominal(self):
        self.compare("""
            struct Box<T> { value: T }
            enum Flag<T> { On, Off }
            fn get<T>(b: Box<T>) -> T { return b.value; }
            fn main() {
                let box: Box<Box<int>> = Box(Box::<int>(4));
                print(get(get(box)));
                print(Flag::<str>.Off != Flag::<str>.On);
            }
        """, b"4\ntrue\n")
        self.reject("struct B<T> { a:T } fn main(){ let b = B::<bool>(1); }",
                    "enum E<T>{ A } fn main(){ print(E::<int>.A == E::<str>.A); }",
                    "struct B<T>{ a:T } fn main(){ let b: B = B(1); }")

    def test_payload(self):
        self.compare("""
            enum Event<T> { End, Value(T, str) }
            fn main() {
                let list = vec[Event<int>]();
                push(list, Event::<int>.Value(3, "a" + "b"));
                collect();
                print(list[0].tag);
                print(Event::<int>.End.tag);
            }
        """, b"1\n0\n")
        self.reject("enum E { V(int) } fn main(){ let e = E.V(false); }",
                    "enum E { V(int) } fn main(){ let e = E.V; }",
                    "enum E { V(int) } fn main(){ let e = E.V(1); e.tag = 3; }")

    def test_match(self):
        self.compare("""
            enum E<T> { End, Data(T, str) }
            fn unpack(e:E<int>) -> int {
                match e { Data(i,s) => {print(s); return i;} End => {return 0;} }
            }
            fn main() {
                let e = E::<int>.Data(7, "x" + "y");
                collect();
                print(unpack(e));
                match E::<int>.End { Data(_,_) => {print(99);} _ => {print(2);} }
            }
        """, b"xy\n7\n2\n")
        prefix = "enum E { A, B(int) } fn main(){ match E.A { "
        self.reject(*(prefix + arms + " } }" for arms in (
            "A => {}", "B => {} A => {}", "_ => {} B(i) => {}", "A => {} A => {}")))

    def test_propagation(self):
        self.compare("""
            fn size(path:str) -> Result<int,str> {
                let s = try_read_file(path)?;
                return Result::<int,str>.Ok(len(s));
            }
            fn wrap(value:Option<int>) -> Option<str> {
                return Option::<str>.Some(text(value?));
            }
            fn main(){
                match size("README.md") { Ok(n) => {print(n > 0);} Err(e) => {print(e);} }
                match size("not-a-real-path/missing") { Ok(_) => {} Err(e) => {print(e);} }
                print(wrap(Option::<int>.None).tag);
                match wrap(Option::<int>.Some(9)) { Some(x) => {print(x);} None => {} }
            }
        """, b"true\nfile read error\n1\n9\n")
        self.reject("fn main(){ let n = Option::<int>.None?; }",
                    "fn f() -> Result<int,int> { let x = try_read_file(\"x\")?; return Result::<int,int>.Ok(1); } fn main(){}")

    def test_callback(self):
        self.compare("""
            fn add(x:int) -> int { return x+1; }
            fn pick() -> fn(int) -> int { return add; }
            fn twice(f:fn(int)->int, n:int) -> int { return f(f(n)); }
            fn main(){ let f = pick(); print(twice(f,40)); }
        """, b"42\n")
        self.reject("fn f(n:int){} fn main(){ let g = f; g(true); }",
                    "fn f(){} fn main(){ let g:fn()->int = f; }")

    def test_closure(self):
        self.compare("""
            fn build(x:str)->fn(str)->str {
                let prefix = x+"!";
                return fn(y:str)->str { return prefix+y; };
            }
            fn main(){
                let f = build("nax");
                collect();
                print(f("os"));
                let mut n = 4;
                let plus = fn(x:int)->int {return n+x;};
                n = 6;
                print(plus(2));
            }
        """, b"nax!os\n6\n")
        self.reject("fn main(){ let mut n = 0; let f = fn(){ n += 1; }; }")

    def test_methods(self):
        self.compare("""
            trait Read { fn get(self:Self) -> int; }
            struct Counter { n:int }
            impl Counter {
                fn add(self:Counter, delta:int){ self.n += delta; }
                fn get(self:Counter)->int{ return self.n; }
            }
            fn load<T:Read>(x:T) -> int { return x.get(); }
            fn main(){ let c = Counter(2); c.add(3); print(load(c)); }
        """, b"5\n")
        self.reject("trait A { fn test(self:Self); } fn run<T:A>(x:T){} fn main(){ run(1); }",
                    "struct S {} impl S { fn bad(n:int){} } fn main(){}")

    def test_namespace(self):
        for name, n in [("left", 40), ("right", 2)]:
            (self.folder / (name+".nax")).write_text(
                "fn hidden()->int{return "+str(n)+";} pub fn get()->int{return hidden();}")
        imports = 'import "left.nax" as a; import "right.nax" as b; '
        self.compare(imports + "fn main(){ print(a::get()+b::get()); }", b"42\n")
        self.src.write_text(imports + "fn main(){ print(a::hidden()); }")
        self.assertIn(b"private", invoke("check", self.src)[2])
        result = subprocess.run([self.seed, "check", self.src], capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"private", result.stdout)

    def test_map_and_conversions(self):
        self.compare("""
            fn main(){
                let m = map[int]();
                for i in 0..500 { m[text(i)] = i; }
                print(remove(m, "1"));
                print(remove(m, "1"));
                m["1"] = 9;
                m["2"] = 8;
                collect();
                let mut sum = 0;
                let mut last = "";
                for k in m { sum += m[k]; last = k; }
                print(sum);
                print(last);
                print(rune_count("中a😀"));
                print(to_int(to_float(-5)/2.0));
            }
        """, b"true\nfalse\n124764\n1\n3\n-2\n")
        self.reject("fn main(){ print(to_int(true)); }","fn main(){ remove(vec[int](),\"a\"); }")

    def test_library(self):
        self.compare("""
            import "std/math.nax" as math;
            import "std/string.nax" as s;
            import "std/convert.nax" as c;
            import "std/collections.nax" as lists;
            fn main(){
                let items = s::chars(s::trim(" 中abc "));
                print(s::join(items,"-"));
                print(s::replace("foo,bar", ",", ":"));
                print(math::clamp(9,1,4));
                match c::parse_int("-9223372036854775808") { Some(n) => {print(n);} None => {} }
                print(c::parse_int("9223372036854775808").tag);
                let v = vec[int]();
                push(v, 9);
                push(v, 2);
                lists::sort(v, fn(a:int,b:int)->bool{return a < b;});
                print(v[0]);
            }
        """, "中-a-b-c\nfoo:bar\n4\n-9223372036854775808\n1\n2\n".encode())

    def test_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "demo_test.nax"
            path.write_text('import "std/test.nax" as t; fn test_sum()->bool{return t::equal(1+1,2);}')
            for mode in MODES:
                result = invoke("test", tmp, "--mode", mode)
                self.assertEqual(result[0], 0, result)
                self.assertIn(b"1 tests, 0 failures", result[1])
            path.write_text("fn test_bad()->bool{return false;}")
            self.assertEqual(invoke("test", path)[0], 1)

    def test_optimization(self):
        self.src.write_text("fn main(){ if false { print(1/0); } print(6*7); }")
        before = invoke("emit", self.src, "-O0")[1]
        after = invoke("emit", self.src, "-O1")[1]
        self.assertIn(b"br_false", before)
        self.assertNotIn(b"br_false", after)
        self.assertIn(b"const 42", after)
        self.assertNotIn(b" / ", after)

    def test_module_cache(self):
        dep = self.folder / "helper.nax"
        self.src.write_text('import "helper.nax"; fn main(){ print(answer()); }')
        dep.write_text("fn answer()->int { return 1; }")
        exe = self.folder / "cached.exe"
        args = ("build", self.src, "-o", exe, "--incremental")
        self.assertEqual(invoke(*args)[0], 0)
        dep.write_text("fn answer()->int { return 2; }")
        status, out, err = invoke(*args)
        self.assertEqual(status, 0, err)
        self.assertIn(b"reuse ", out)
        self.assertIn(b"compile ", out)
        self.assertEqual(subprocess.check_output([exe]), b"2\n")
        for obj in (self.folder / "cached.exe.nax-objects").glob("*.o"):
            obj.write_bytes(b"corrupt")
        dep.write_text("fn answer()->int { return 3; }")
        self.assertNotIn(b"reuse ", invoke(*args)[1])
        self.assertEqual(subprocess.check_output([exe]), b"3\n")

    def test_bootstrap_driver(self):
        import json
        pkg = self.folder / "local"
        pkg.mkdir(exist_ok=True)
        (pkg / "a.nax").write_text("pub enum E { A, B } pub fn get()->E { return E.A; }")
        (self.folder / "naxos.json").write_text(json.dumps({"dependencies": {"lib": "local"}}))
        self.src.write_text('import "@lib/a.nax" as l; fn main(){print(l::get()==l::E.A);}')
        opts = ("--bootstrap", self.seed)
        result = invoke("pkg", "lock", self.src, *opts)
        self.assertEqual(result[0], 0, result)
        for mode in MODES:
            self.assertEqual(invoke("run", self.src, *opts, "--mode", mode, "--locked"),
                             (0, b"true\n", b""))
        exe = self.folder / "bridge.exe"
        args = ("build", self.src, *opts, "-g", "--incremental", "-o", exe)
        self.assertEqual(invoke(*args)[0], 0)
        self.assertIn(b"up to date", invoke(*args)[1])
        self.assertEqual(subprocess.check_output([exe]), b"true\n")
        self.src.write_text('fn a(){let n = missing;} fn main(){print(unknown);}')
        status, _, err = invoke("check", self.src, *opts)
        self.assertEqual(status, 1)
        self.assertEqual(err.count(b"error:"), 2)

    @unittest.skipUnless(HOST_SUPPORTED, "self-hosting verification on Linux x86-64")
    def test_shared_llvm_fixed_point(self):
        compiler = self.folder / "gen2"
        status, _, err = invoke("build", COMPILER, "--bootstrap", self.seed, "-O1", "-o", compiler)
        self.assertEqual(status, 0, err)
        args = ("emit", COMPILER, "-O0", "--kind", "llvm", "--bootstrap")
        first = invoke(*args, self.seed)
        self.assertEqual(first[0], 0, first[2])
        self.assertEqual(first, invoke(*args, compiler))

    def test_generic_checks(self):
        self.compare("""
            fn main(){let v:Option<int>=Option::<int>.Some(1); print(v.tag>=0);}
        """, b"true\n")
        self.reject("fn bad<T>(x:T)->int { return missing; } fn main(){}",
                    "fn f<T>(x:T){ if true {let y=x;} print(y); } fn main(){}")

    def test_constants(self):
        self.compare("""
            type Count = int;
            const BASE = 6;
            const N:Count = BASE * (4+3);
            const OK = true;
            fn size()->Count{return N;}
            fn main(){ if OK {print(size());} print(N>=42); }
        """, b"42\ntrue\n")
        self.reject("const X=3/0; fn main(){}", "const Y=read(); fn main(){}",
                    "const X:bool=3; fn main(){}")

    def test_tuple(self):
        self.compare("""
            fn pair<T>(v:T)->(T,int){return (v,42);}
            fn main(){
                let (s,n)=pair("hello");
                print(s);
                let mut a=1; let mut b=n;
                (a,b)=(b,a);
                print(a); print(b);
            }
        """, b"hello\n42\n1\n")
        self.reject("fn main(){let (x,y)=1;}", "fn main(){let (x,y)=(1,2,3);}",
                    "fn main(){let a=1; (a,_)=(2,3);}")

    def test_sequences(self):
        self.compare("""
            fn main(){
                let v=[1,2,3];
                let w=v[1..3]; w[0]=7;
                for i,x in w { print(i+x); }
                print(v[1]); print("abc"[0..2]); print(len(ints(2)[1..1]));
            }
        """, b"7\n4\n2\nab\n0\n")
        self.reject("fn main(){let v=[1,true];}", "fn main(){let v=[2]; let x=v[false..1];}")

    def test_bits(self):
        self.compare("""
            const MASK=0xf << 4;
            fn main(){
                print(MASK | 0b11);
                print((~0o7 & 0xff) ^ 1);
                print(-8 >> 2); print(1<<65);
                print(2.5E-1 * 1e3);
            }
        """, b"243\n249\n-2\n2\n250\n")
        self.reject("fn main(){print(1.0 & 1.0);}", "fn main(){print(0b9);}")

    def test_widths(self):
        self.compare("""
            fn main(){
                let a:u8=u8(255); print(a+u8(2));
                print(i8(130)); print(u16(-1));
                print(u64(-1)/u64(2)); print(u64(-1));
                print(f32(16777217)); print(to_int(f64(3.5)));
            }
        """, b"1\n-126\n65535\n9223372036854775807\n18446744073709551615\n16777216\n3\n")
        self.reject("fn main(){print(i32(1)+u32(2));}")

    def test_generic_methods(self):
        source = """
            struct Box<T> { x:T }
            impl<T> Box<T> {
                fn get(self:Box<T>) -> T { return self.x; }
                fn ok(self:Box<T>) -> bool { return true; }
            }
            trait Read { fn get(self:Self) -> int; }
            trait Check { fn ok(self:Self) -> bool; }
            fn read_box<X:Check+Read>(b:X) -> int {
                if b.ok() { return b.get(); }
                return 0;
            }
        """
        self.compare(source + 'fn main(){print(read_box(Box(7)));print(Box("str").get());}', b"7\nstr\n")
        self.reject(source + 'fn main(){print(read_box(Box("str")));}')

    def test_guards(self):
        self.compare("""
            enum Item { Value(int), Empty }
            fn add(n:int)->fn(int)->int { return fn(x:int)->int { return x+n; }; }
            fn main(){
                match Item.Value(7) {
                    Value(n) if n<0 => {print(0);}
                    Value(x) if x>5 => {print(add(x)(2));}
                    _ => {print(1);}
                }
                match "abc" { "abc"=>{ print([add(2)][0](3)); } _=>{print(0);} }
                match 1 { 2=>{print(3);} _=>{print(4);} }
            }
        """, b"9\n5\n4\n")
        self.reject("fn main(){match 1 {1=>{}}}", "fn main(){print(2(1));}")

    def test_sets(self):
        self.compare("""
            import "std/collections.nax" as c;
            struct Key { id:int }
            fn eq(a:Key,b:Key)->bool { return a.id==b.id; }
            fn main(){
                let m = c::Map(vec[Key](), vec[str](), eq);
                m.put(Key(1),"a");
                m.put(Key(2),"b");
                print(m.put(Key(2),"c"));
                print(m.remove(Key(1)));
                match m.get(Key(2)) { Some(v)=>{print(v);} None=>{} }
                let s = c::set_of(eq);
                s.insert(Key(3));
                print(s.insert(Key(3)));
                let t = c::set_of(eq);
                t.insert(Key(4));
                print(len(s.union(t).items));
                print(len(s.intersection(t).items));
                let q = c::Queue(vec[int](),vec[int]());
                q.enqueue(2);
                q.enqueue(3);
                match q.dequeue() { Some(n)=>{print(n);} None=>{} }
            }
        """, b"false\ntrue\nc\nfalse\n2\n0\n2\n")

    def test_unicode(self):
        self.compare("""
            import "std/unicode.nax" as u;
            fn main(){
                let c:char='中';
                let n=42;
                print(f"x{c}={n}!");
                print(c=='中');
                match u::decode("中😀") {
                    Some(xs)=>{ print(xs[1]); } None=>{}
                }
                match u::encode(0x1f600) { Some(s)=>{ print(s); } None=>{} }
                match u::decode(byte_str(255)) { Some(xs)=>{} None=>{print(0);} }
            }
        """, "x中=42!\ntrue\n128512\n😀\n0\n".encode())
        self.reject("fn main(){ let x:char='ab'; }")

    def test_attempt(self):
        self.compare("""
            fn bad()->int { return 1/0; }
            fn nested()->int {
                match attempt(bad) { Ok(n)=>{return n;} Err(e)=>{print(e);} }
                collect();
                return 7;
            }
            fn main(){
                match attempt(nested) { Ok(n)=>{print(n);} Err(e)=>{print(e);} }
                match attempt(fn()->str{return read_file("");}) { Err(e)=>{print(e);} _=>{} }
                print(1);
            }
        """, b"division by zero\n7\nfile read error\n1\n")
        self.reject("fn main(){attempt(fn(){});}")
        self.src.write_text("fn bad(){print(1/0);}\nfn main(){trace_calls(true);bad();}")
        for mode in MODES:
            code, out, err = invoke("run", self.src, "--mode", mode)
            self.assertEqual(code, 70)
            self.assertIn(b"  at " + str(self.src).encode() + b":2:", err)

    def test_std_expanded(self):
        self.compare("""
            import "std/math.nax" as m;
            import "std/string.nax" as s;
            import "std/convert.nax" as c;
            import "std/collections.nax" as a;
            import "std/test.nax" as t;
            import "std/fs.nax" as fs;
            fn main(){
                print(m::gcd(42,-18));
                print(m::floor(-1.2));
                print(s::ascii_upper("a中b"));
                match c::format_int(-255,16) { Some(x)=>{print(x);} _=>{} }
                let xs = a::filter([1,2,3],fn(x:int)->bool{return x>1;});
                print(a::fold(xs,0,fn(x:int,y:int)->int{return x+y;}));
                print(t::raises(fn()->int{return 1/0;},"division by zero"));
                match fs::try_write("","abc") { Err(e)=>{print(e);} _=>{} }
            }
        """, "6\n-2\nA中B\n-ff\n5\ntrue\nfile write error\n".encode())

    def test_json(self):
        self.compare(r"""
            import "std/json.nax" as j;
            fn main(){
                let s = "{\"key\":[true,null,-1.0e2,\"\\ud83d\\ude00\"]}";
                match j::parse(s) {
                    Some(x)=>{ match j::stringify_json(x) { Some(y)=>{print(y);} _=>{} } }
                    None=>{}
                }
                for bad in ["01","[1,]","\"\\ud800\"","true false","{\"x\":1,\"x\":2}"] {
                    match j::parse(bad) { Some(v)=>{print(1);} None=>{write(0);} }
                }
            }
        """, '{"key":[true,null,-1.0e2,"😀"]}\n00000'.encode())

    def test_workers(self):
        self.compare("""
            fn sum(n:int)->int{
                let mut total=0;
                for i in 0..n { total+=i; }
                return total;
            }
            fn main(){
                let (a,b)=fork_join(sum,1000,2000);
                collect();
                print(a);
                print(b);
            }
        """, b"499500\n1999000\n")
        self.reject("fn f(n:int)->int{print(n);return n;} fn main(){fork_join(f,1,2);}",
                    "fn f(n:int)->int{return 1/n;} fn main(){fork_join(f,1,2);}")

    def test_async(self):
        self.compare("""
            import "std/tasks.nax" as tasks;
            async fn twice(x:int)->int {
                write(x);
                let y = x+1;
                yield;
                write(y);
                yield;
                return x*2;
            }
            async fn chain(x:int)->int {
                let y=await twice(x);
                return y+1;
            }
            fn main(){
                let a=twice(1);
                let b=twice(3);
                print("start");
                let (x,y)=tasks::join(a,b);
                print(x+y);
                collect();
                print(await a);
                print(await chain(4));
                let values=tasks::gather([twice(5),twice(7)]);
                print(values[1]);
            }
        """, b"start\n13248\n2\n459\n576814\n")
        self.reject("fn main(){ yield; }","fn main(){print(await 2);}",
                    "async fn a(){return;} fn main(){}")
