"""Developer tools through their public CLI and stdio protocols."""

import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from naxos.formatter import format_source
from tests.test_backends import invoke


def message(method, params=None, request_id=None):
    request = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if request_id is not None:
        request["id"] = request_id
    body = json.dumps(request, ensure_ascii=False).encode()
    return f"Content-Length: {len(body)}\r\n\r\n".encode() + body


class ToolTests(unittest.TestCase):
    def test_fmt(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "program.nax"
            source = 'fn main(){/* a /* b */ c */let v=1+2;print("a // b");}// end\n'
            path.write_text(source)
            self.assertEqual(invoke("fmt", "--check", folder)[0], 1)
            self.assertEqual(path.read_text(), source)
            self.assertEqual(invoke("fmt", folder)[0], 0)
            self.assertEqual(invoke("fmt", "--check", path), (0, b"", b""))
            self.assertIn("    let v = 1 + 2;", path.read_text())
            self.assertIn("/* a /* b */ c */", path.read_text())
            self.assertEqual(invoke("run", path), (0, b"a // b\n", b""))
            for example in Path("examples").glob("*.nax"):
                result = format_source(example.read_text("utf-8"))
                self.assertEqual(format_source(result), result)

    def test_library_diagnostics(self):
        from naxos.lsp import analyze
        issues, symbols = analyze("untitled:math", "pub fn minus(x:int)->int{return -x;}")
        self.assertEqual(issues, [])
        self.assertIn("minus", symbols)
        self.assertIn("return -x;", format_source("fn minus(x:int)->int{return -x;}"))

    def test_repl(self):
        text = """let mut x = 2;
print(x);
x += 1;
fn twice(a:int)->int {
    return a+a;
}
twice(x)
1/0
x
:reset
x
:quit
"""
        status, out, err = invoke("repl", data=text.encode())
        self.assertEqual((status, out), (0, b"2\n6\n3\n"))
        self.assertIn(b"division by zero", err)
        self.assertIn(b"unknown variable", err)

    def test_lsp(self):
        doc = {"uri": "untitled:demo.nax"}
        source = "fn one()->int{return 1;}\nfn main(){print(one());}"
        bad = "fn main(){/*😀*/ print(bad);}"
        pos = {"textDocument": doc, "position": {"line": 1, "character": 17}}
        data = b"".join([
            message("initialize", {}, 0),
            message("initialized"),
            message("textDocument/didOpen", {"textDocument": {**doc, "text": source}}),
            message("textDocument/definition", pos, 1),
            message("textDocument/hover", pos, 2),
            message("textDocument/completion", pos, 3),
            message("textDocument/formatting", pos, 4),
            message("textDocument/didChange", {"textDocument": doc, "contentChanges": [{"text": bad}]}),
            message("textDocument/didClose", {"textDocument": doc}),
            message("shutdown", {}, 5),
            message("exit"),
        ])
        status, output, err = invoke("lsp", data=data)
        self.assertEqual((status, err), (0, b""))
        stream = io.BytesIO(output)
        replies = []
        while line := stream.readline():
            size = int(line.split(b":")[1])
            self.assertEqual(stream.readline(), b"\r\n")
            replies.append(json.loads(stream.read(size)))
        self.assertIn("capabilities", replies[0]["result"])
        self.assertEqual(replies[1]["params"]["diagnostics"], [])
        self.assertEqual(replies[2]["result"]["range"]["start"]["line"], 0)
        self.assertIn("one", replies[3]["result"]["contents"]["value"])
        self.assertIn({"label": "one"}, replies[4]["result"])
        self.assertIn("    print(one());", replies[5]["result"][0]["newText"])
        issue = replies[6]["params"]["diagnostics"][0]
        self.assertEqual(issue["range"]["start"]["character"], bad.index("bad") + 1)
        self.assertEqual(replies[7]["params"]["diagnostics"], [])
        self.assertIsNone(replies[8]["result"])

    def test_inspection(self):
        from naxos.lsp import Server
        with TemporaryDirectory() as folder:
            file = Path(folder)/"math.nax"
            file.write_text("/// Increment\npub fn inc(n:int)->int{let unused=1;return n+1;}\nfn hidden(){}")
            self.assertIn(b"unused binding", invoke("lint",file)[1])
            code, out, err = invoke("doc",file)
            self.assertEqual(code,0,err)
            self.assertIn(b"Increment",out)
            self.assertNotIn(b"hidden",out)
        server = Server(io.BytesIO())
        source = "fn main(){let x=1; if true {let x=2; print(x);} print(x);}"
        doc = {"uri":"untitled:test"}
        server.handle("textDocument/didOpen",{"textDocument":{**doc,"text":source}})
        at = {"textDocument":doc,"position":{"line":0,"character":source.rindex("x")}}
        refs = server.handle("textDocument/references",at)
        self.assertEqual(len(refs),1)
        edit = server.handle("textDocument/rename",{**at,"newName":"total"})
        self.assertEqual(len(edit["changes"][doc["uri"]]),2)

    def test_debugger(self):
        from naxos.debugger import Adapter
        with TemporaryDirectory() as folder:
            file = Path(folder)/"debug.nax"
            file.write_text("fn main(){\nlet n=42;\nprint(n);\n}")
            stream = io.BytesIO()
            server = Adapter(stream)
            def request(command, **args):
                server.handle(dict(seq=1,command=command,arguments=args))
            request("initialize")
            request("launch",program=str(file))
            request("setBreakpoints",source={"path":str(file)},breakpoints=[{"line":3}])
            request("configurationDone")
            self.assertTrue(server.paused.wait(5))
            request("stackTrace")
            request("variables",variablesReference=1)
            request("continue")
            server.worker.join(5)
            output = stream.getvalue()
            for snippet in (b'"reason": "breakpoint"', b'"value": "42"', b'"event": "terminated"'):
                self.assertIn(snippet, output)
