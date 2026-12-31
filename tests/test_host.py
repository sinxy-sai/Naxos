"""The optional system library uses the same explicit ABI as user libraries."""
import os
from pathlib import Path
import tempfile
import unittest

from tests.test_backends import invoke, MODES


class HostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.folder = Path(temp.name)
        cls.lib = cls.folder / ("host.dll" if os.name == "nt" else "host.so")
        cls.src = cls.folder / "host.nax"
        code, _, error = invoke("host", "-o", cls.lib)
        if code:
            raise RuntimeError(error)

    def compare(self, src, expected, *args):
        self.src.write_text(src, "utf-8")
        for mode in MODES:
            with self.subTest(mode=mode):
                result = invoke("run", self.src, "--mode", mode, "--lib", self.lib, "--", *args)
                self.assertEqual(result, (0, expected, b""))

    def test_host(self):
        self.compare("""
            import "std/time.nax" as t;
            import "std/os.nax" as os;
            import "std/random.nax" as r;
            import "std/path.nax" as p;
            fn main(){
                let start = t::monotonic_ms();
                print(t::sleep_ms(1) && t::monotonic_ms()>=start && t::unix_ms()>0);
                print(p::join("/a/b","../c"));
                print(r::seeded(0).next());
                match os::cwd() { Some(s)=>{print(len(s)>0);} None=>{} }
                print(os::args()[0]);
            }
        """, b"true\n/a/c\n48270\ntrue\narg\n", "arg")

    def test_streams(self):
        self.compare(r"""
            import "std/filesystem.nax" as fs;
            fn work()->Option<int> {
                let dir = arg(0)+"/files";
                let path = dir+"/bytes";
                if !fs::mkdir(dir) { return Option::<int>.None; }
                let f = fs::open(path,"w")?;
                print(f.write("a\0b") && f.flush() && f.tell()==3 && f.close());
                print(f.close());
                let g = fs::open(path,"r")?;
                g.seek(1);
                print(g.read(8)?);
                g.close();
                print(fs::size(path));
                print(len(fs::entries(dir)?));
                print(fs::rename(path,path+"2") && fs::delete(path+"2") && fs::rmdir(dir));
                return Option::<int>.Some(0);
            }
            fn main(){work();}
        """, b"true\nfalse\n\0b\n3\n1\ntrue\n", self.folder)

    def test_loopback(self):
        self.compare(r"""
            import "std/net.nax" as net;
            fn exchange()->Option<bool> {
                let server=net::listen_local(0)?;
                let client=net::connect("127.0.0.1",server.port())?;
                let peer=server.accept()?;
                print(client.timeout_ms(3000) && peer.timeout_ms(3000));
                client.send("a\0");
                client.send("b");
                print(peer.read_exact(3)?);
                peer.send("ok");
                print(client.read_exact(2)?);
                print(peer.close() && client.close() && server.close());
                return Option::<bool>.Some(true);
            }
            fn main(){exchange();}
        """, b"true\na\0b\nok\ntrue\n")
