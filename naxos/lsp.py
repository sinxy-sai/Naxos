"""Small Language Server Protocol server over standard input and output."""

import json
import re
from .inspection import bindings
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from .compiler import BUILTINS, compile_project
from .formatter import format_source
from .lexer import Diagnostic, KEYWORDS, Token, lex
from .project import Project


def units(text):
    return len(text.encode("utf-16-le")) // 2


def span(source, token):
    line = token.line - 1
    text = source.split("\n")[line]
    column = units(text[:token.column-1])
    return {"start": {"line": line, "character": column},
            "end": {"line": line, "character": column + units(token.text)}}


def document_path(uri):
    parsed = urlsplit(uri)
    if parsed.scheme == "file" and parsed.netloc in ("", "localhost"):
        return str(Path(url2pathname(parsed.path)))
    return "<unsaved>"


def analyze(uri, source):
    path = document_path(uri)
    project = Project(path, recover=True)
    try:
        library = any(t.kind == "pub" for t in lex(source, path))
        project.load(source, path, imports=path != "<unsaved>", isolated=library)
        compile_project(project)
    except (Diagnostic, RecursionError) as exc:
        project.errors.append(exc if isinstance(exc, Diagnostic) else
                              Diagnostic(Token("eof", "", 1, 1, path), "nesting limit exceeded"))
    diagnostics = []
    for exc in project.errors:
        if exc.token.path == path and not exc.message.startswith("missing entry"):
            diagnostics.append({"range": span(source, exc.token), "severity": 1,
                                "source": "naxos", "message": exc.message})
    symbols = {}
    for item in [*project.functions, *project.types, *project.traits]:
        token = item.token
        if token.path != path:
            continue
        name = token.text.rsplit("$", 1)[-1]
        token = replace(token, text=name)
        detail = name
        if hasattr(item, "params"):
            args = ", ".join(f"{p.text}: {t}" for p, t in item.params)
            detail = f"fn {name}({args}) -> {item.result}"
        area = span(source, token)
        symbols[name] = {"name": name, "detail": detail, "range": area,
                         "selectionRange": area, "kind": 12 if hasattr(item, "params") else 23}
    return diagnostics, symbols


def token_at(source, position):
    try:
        for token in lex(source):
            if token.line - 1 != position["line"]:
                continue
            area = span(source, token)
            if area["start"]["character"] <= position["character"] < area["end"]["character"]:
                if token.kind == "name":
                    return token.text
    except Diagnostic:
        pass
    return ""


class Server:
    def __init__(self, stream):
        self.stream = stream
        self.documents = {}
        self.stopping = False

    def send(self, **payload):
        data = json.dumps({"jsonrpc": "2.0", **payload}, ensure_ascii=False).encode()
        self.stream.write(f"Content-Length: {len(data)}\r\n\r\n".encode() + data)
        self.stream.flush()

    def handle(self, method, params):
        if method == "initialize":
            return {"capabilities": {
                "textDocumentSync": 1, "documentSymbolProvider": True,
                "referencesProvider": True, "renameProvider": True,
                "definitionProvider": True, "hoverProvider": True,
                "completionProvider": {}, "documentFormattingProvider": True,
            }}
        if method == "shutdown":
            self.stopping = True
            return None
        doc = params.get("textDocument", {})
        uri = doc.get("uri", "")
        if method in ("textDocument/didOpen", "textDocument/didChange", "textDocument/didClose"):
            issues = []
            if method.endswith("Close"):
                self.documents.pop(uri, None)
            else:
                source = doc["text"] if method.endswith("Open") else params["contentChanges"][-1]["text"]
                issues, symbols = analyze(uri, source)
                self.documents[uri] = source, symbols
            self.send(method="textDocument/publishDiagnostics",
                      params={"uri": uri, "diagnostics": issues})
            return None
        source, symbols = self.documents.get(uri, ("", {}))
        if method == "textDocument/documentSymbol":
            return list(symbols.values())
        if method == "textDocument/completion":
            return [{"label": name} for name in sorted(KEYWORDS | BUILTINS.keys() | symbols.keys())]
        if method == "textDocument/formatting":
            lines = source.split("\n")
            area = {"start": {"line": 0, "character": 0},
                    "end": {"line": len(lines)-1, "character": units(lines[-1])}}
            return [{"range": area, "newText": format_source(source)}]
        if method in ("textDocument/references", "textDocument/rename", "textDocument/definition"):
            pos = params["position"]
            name = token_at(source, pos)
            for decl, uses in bindings(source, document_path(uri))[0].items():
                if decl.text != name:
                    continue
                areas = [span(source,t) for t in [decl,*uses]]
                if not any(a["start"]["line"] == pos["line"] and
                           a["start"]["character"] <= pos["character"] < a["end"]["character"]
                           for a in areas):
                    continue
                if method.endswith("definition"):
                    return {"uri":uri, "range":areas[0]}
                if method.endswith("references"):
                    if not params.get("context",{}).get("includeDeclaration",False):
                        areas = areas[1:]
                    return [{"uri":uri,"range":a} for a in areas]
                new = params["newName"]
                if (not re.fullmatch(r"[A-Za-z_]\w*", new, re.ASCII) or new in KEYWORDS
                        or new in BUILTINS or any(t.text == new for t in lex(source))):
                    raise ValueError("invalid or occupied name")
                edits = [{"range":a,"newText":new} for a in areas]
                return {"changes":{uri:edits}}
            if not method.endswith("definition"):
                return None
        if method in ("textDocument/hover", "textDocument/definition"):
            info = symbols.get(token_at(source, params["position"]))
            if info:
                if method.endswith("definition"):
                    return {"uri": uri, "range": info["range"]}
                return {"contents": {"kind": "plaintext", "value": info["detail"]}}
            return None
        raise NotImplementedError(method)


def serve(stdin, stdout):
    server = Server(stdout)
    while True:
        headers = {}
        while True:
            line = stdin.readline()
            if not line:
                return 0
            if not line.strip():
                break
            key, _, value = line.partition(b":")
            headers[key.lower()] = value.strip()
        try:
            length = int(headers[b"content-length"])
            if not 0 < length <= 32 * 1024 * 1024:
                return 1
            request = json.loads(stdin.read(length))
            if not isinstance(request, dict):
                raise ValueError()
        except (KeyError, ValueError):
            server.send(id=None, error={"code": -32700, "message": "Invalid JSON-RPC frame"})
            continue
        method = request.get("method")
        if method == "exit":
            return 0 if server.stopping else 1
        try:
            result = server.handle(method, request.get("params") or {})
        except NotImplementedError:
            if "id" in request:
                server.send(id=request["id"], error={"code": -32601, "message": "Method not found"})
        except (Diagnostic, ValueError, OSError, LookupError, TypeError, AttributeError, RecursionError) as exc:
            if "id" in request:
                server.send(id=request["id"], error={"code": -32602, "message": str(exc)})
        else:
            if "id" in request:
                server.send(id=request["id"], result=result)
