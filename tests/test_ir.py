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
