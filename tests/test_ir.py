import unittest

from naxos.compiler import compile_source
from naxos import ssa


class IRTests(unittest.TestCase):
    def test_ssa(self):
        p = compile_source("""
            fn sum(n:int)->int {
                let mut x=0;
                for i in 0..n {
                    if i%2==0 {x+=i;} else {x-=i;}
                }
                return x;
            }
            fn main(){print(sum(4));}
        """)
        blocks = ssa.convert(p.functions["sum"])
        self.assertIn(" = phi(", ssa.listing(p))
        self.assertTrue(any(b.start in blocks[s].dominators for b in blocks.values()
                            for s in b.predecessors))
        names = set()
        for b in blocks.values():
            for reg, incoming in b.phis.items():
                self.assertEqual(set(incoming), b.predecessors)
                self.assertIn(reg, b.live_in)
            for dst, _, _ in b.instructions:
                if dst:
                    self.assertNotIn(dst, names)
                    names.add(dst)

    def test_optimizations(self):
        from naxos import optimizer
        from tests.test_bootstrap import run_vm
        p = compile_source("""
            fn twice(n:int)->int{return n*2;}
            fn step(n:int,a:int,b:int)->int{
                if n==0{return a;}
                return step(n-1,b,a);
            }
            fn total(n:int)->int {
                let mut x=0;
                for i in 0..n { x+=twice(n); }
                return x;
            }
            fn main(){print(step(10001,3,4));print(total(5));}
        """)
        out = optimizer.optimize(p, 3)
        self.assertEqual(run_vm(out), (0,b"4\n50\n",b""))
        self.assertFalse(any(i.op=="call" for name in ("step","total")
                             for i in out.functions[name].code))
        loop = out.functions["total"].code
        header = next(i.data for i in loop if i.op=="jump")
        self.assertLess(next(pc for pc,i in enumerate(loop) if i.op=="*"), header)

    def test_limits(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from tests.test_backends import invoke, MODES
        with TemporaryDirectory() as folder:
            src = Path(folder)/"limits.nax"
            src.write_text("""
                fn use()->int { let b=ints(10); return len(b); }
                fn main(){
                    let a=ints(10);
                    print(len(a));
                    print(use());
                }
            """)
            for mode in MODES:
                cmd = ("run",src,"--mode",mode)
                self.assertEqual(invoke(*cmd,"--heap-limit","96"), (0,b"10\n10\n",b""))
                self.assertIn(b"heap limit", invoke(*cmd,"--heap-limit","80")[2])
                self.assertIn(b"call depth", invoke(*cmd,"--max-depth","1")[2])
            src.write_text("fn main(){print(read());}")
            self.assertIn(b"input limit", invoke("run",src,"--input-limit","2",data=b"123")[2])

    def test_image(self):
        from naxos import image
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from tests.test_backends import invoke
        with TemporaryDirectory() as folder:
            src = Path(folder)/"portable.nax"
            out = src.with_suffix(".nxb")
            src.write_text('fn main(){let s="x";print(s+arg(0));}')
            self.assertEqual(invoke("emit",src,"--kind","nxb","-o",out)[0], 0)
            src.unlink()
            self.assertEqual(invoke("run",out,"--","yz"), (0,b"xyz\n",b""))
            raw = out.read_bytes()
            for bad in [raw[:-1], b"bad", raw[:4]+b"\x02"+raw[5:]]:
                with self.assertRaises(ValueError):
                    image.loads(bad)
            p = image.loads(raw)
            p.functions["main"].code[0].dst = 10000
            with self.assertRaises(ValueError):
                image.loads(image.dumps(p))
