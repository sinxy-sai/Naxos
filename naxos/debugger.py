"""One VM launch per stdio Debug Adapter Protocol session."""

from io import BytesIO
import json
from pathlib import Path
import threading

from .compiler import compile_project
from .lexer import Diagnostic
from .project import Project
from .vm import execute


class Disconnect(Exception):
    pass


class Output:
    def __init__(self, adapter, category):
        self.adapter, self.category = adapter, category

    def write(self, data):
        self.adapter.event("output", category=self.category, output=data.decode("utf-8","replace"))

    def flush(self):
        pass


def show(value):
    if isinstance(value,(bytes,memoryview)):
        return repr(bytes(value[:256]))
    if isinstance(value,(list,dict)):
        return f"{type(value).__name__} ({len(value)})"
    return str(value)[:256]


class Adapter:
    def __init__(self, out):
        self.out = out
        self.seq = 0
        self.writer = threading.Lock()
        self.breakpoints = {}
        self.stack = []
        self.last = None
        self.action = "continue"
        self.depth = 0
        self.resume = threading.Event()
        self.paused = threading.Event()
        self.closed = False
        self.worker = None
        self.program = None

    def send(self, **msg):
        with self.writer:
            self.seq += 1
            data = json.dumps(dict(seq=self.seq, **msg)).encode()
            self.out.write(f"Content-Length: {len(data)}\r\n\r\n".encode()+data)
            self.out.flush()

    def event(self, event, **body):
        self.send(type="event", event=event, body=body)

    def stop(self):
        self.closed = True
        self.resume.set()

    def before(self, stack):
        if self.closed:
            raise Disconnect()
        frame = stack[-1]
        token = frame.fn.code[frame.pc].token
        here = (token.path, token.line, len(stack))
        if here == self.last and frame.pc > self.last_pc and self.action != "pause":
            self.last_pc = frame.pc
            return
        self.last, self.last_pc = here, frame.pc
        hit = token.line in self.breakpoints.get(token.path, ())
        if not (hit or self.action in ("stepIn","pause","entry")
                or self.action == "next" and len(stack)<=self.depth
                or self.action == "stepOut" and len(stack)<self.depth):
            return
        self.stack = list(reversed(stack))
        self.depth = len(stack)
        reason = self.action if self.action in ("entry","pause") else "breakpoint" if hit else "step"
        self.resume.clear()
        self.paused.set()
        self.event("stopped", reason=reason, threadId=1, allThreadsStopped=True)
        if not self.closed:
            self.resume.wait()
        if self.closed:
            raise Disconnect()

    def run(self):
        try:
            status = execute(self.program,BytesIO(),Output(self,"stdout"),Output(self,"stderr"),
                             self.argv,debugger=self.before)
            self.event("exited",exitCode=status)
        except Disconnect:
            pass
        finally:
            self.event("terminated")

    def handle(self, req):
        cmd, args = req["command"], req.get("arguments",{})
        response = dict(type="response",request_seq=req["seq"],command=cmd)
        body = {}
        try:
            if cmd == "initialize":
                body = {"supportsConfigurationDoneRequest":True,"supportsTerminateRequest":True}
            elif cmd == "launch":
                if self.program:
                    raise ValueError("already launched")
                file = Path(args["program"]).resolve()
                project = Project(str(file))
                project.load(file.read_text("utf-8-sig"),str(file),imports=True)
                p = compile_project(project)
                if p.externals:
                    raise ValueError("debugging foreign libraries is unsupported")
                self.program, self.argv = p, args.get("args",[])
                self.action = "entry" if args.get("stopOnEntry") else "continue"
            elif cmd == "setBreakpoints":
                path = str(Path(args["source"]["path"]).resolve())
                lines = {i.token.line for f in self.program.functions.values()
                         for i in f.code if i.token.path == path}
                wanted = [bp["line"] for bp in args["breakpoints"]]
                self.breakpoints[path] = set(wanted) & lines
                body["breakpoints"] = [dict(verified=x in lines,line=x) for x in wanted]
            elif cmd == "threads":
                body["threads"] = [{"id":1,"name":"main"}]
            elif cmd == "stackTrace":
                frames = []
                for i,frame in enumerate(self.stack):
                    t = frame.fn.code[max(0,frame.pc-int(i>0))].token
                    frames.append(dict(id=i+1,name=frame.fn.name,line=t.line,column=t.column,
                                       source={"path":t.path,"name":Path(t.path).name}))
                body = dict(stackFrames=frames,totalFrames=len(frames))
            elif cmd == "scopes":
                body["scopes"] = [dict(name="Locals",variablesReference=args["frameId"],expensive=False)]
            elif cmd == "variables":
                frame = self.stack[args["variablesReference"]-1]
                body["variables"] = [dict(name=name,value=show(frame.registers[r]),
                                          type=frame.fn.types[r],variablesReference=0)
                                     for name,r in frame.fn.locals if frame.registers[r] is not None]
            elif cmd in ("continue","next","stepIn","stepOut"):
                if not self.paused.is_set():
                    raise ValueError("VM is not stopped")
                self.action = cmd
                if cmd == "continue":
                    body["allThreadsContinued"] = True
            elif cmd == "configurationDone":
                if not self.program or self.worker:
                    raise ValueError("expected a new launch")
            elif cmd == "pause":
                self.action = "pause"
            elif cmd not in ("disconnect","terminate","setExceptionBreakpoints"):
                raise ValueError("unsupported request")
        except (ValueError,Diagnostic,OSError,AttributeError,LookupError,TypeError,RecursionError) as e:
            self.send(**response,success=False,message=str(e))
            return
        self.send(**response,success=True,body=body)
        if cmd == "launch":
            self.event("initialized")
        elif cmd == "configurationDone":
            self.worker = threading.Thread(target=self.run,daemon=True)
            self.worker.start()
        elif cmd in ("continue","next","stepIn","stepOut"):
            self.paused.clear()
            self.resume.set()
        elif cmd in ("disconnect","terminate"):
            self.stop()


def serve(stdin, stdout):
    adapter = Adapter(stdout)
    try:
        while not adapter.closed:
            headers = {}
            while True:
                line = stdin.readline()
                if not line:
                    return 0
                if not line.strip():
                    break
                key,_,value = line.partition(b":")
                headers[key.lower()] = value.strip()
            length = int(headers[b"content-length"])
            if not 0 < length <= 16<<20:
                return 1
            adapter.handle(json.loads(stdin.read(length)))
        return 0
    except (ValueError,KeyError,TypeError):
        return 1
    finally:
        adapter.stop()
        if adapter.worker:
            adapter.worker.join(timeout=2)
