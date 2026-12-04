"""Run the candidate with a read-only runtime and input, and a separate result mount."""

from contextlib import contextmanager
import ctypes as C
import errno
import os
from pathlib import Path
import resource
import signal
import subprocess
from tempfile import TemporaryFile
from time import monotonic, sleep


@contextmanager
def network_filter():
    lib=C.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes=[C.c_uint32]
    lib.seccomp_init.restype=C.c_void_p
    lib.seccomp_rule_add.argtypes=[C.c_void_p,C.c_uint32,C.c_int,C.c_uint]
    lib.seccomp_syscall_resolve_name.argtypes=[C.c_char_p]
    lib.seccomp_export_bpf.argtypes=[C.c_void_p,C.c_int]
    lib.seccomp_release.argtypes=[C.c_void_p]
    ctx=lib.seccomp_init(0x7fff0000)
    if not ctx:
        raise RuntimeError("seccomp filter unavailable")
    with TemporaryFile() as program:
        try:
            for name in (b"socket",b"socketpair",b"io_uring_setup",b"io_uring_enter",b"io_uring_register"):
                syscall=lib.seccomp_syscall_resolve_name(name)
                if syscall<0 or lib.seccomp_rule_add(ctx,0x00050000|errno.EPERM,syscall,0):
                    raise RuntimeError("could not build offline filter")
            if lib.seccomp_export_bpf(ctx,program.fileno()):
                raise RuntimeError("could not export offline filter")
        finally:
            lib.seccomp_release(ctx)
        program.seek(0)
        yield program.fileno()


def tree_memory(initial):
    edges={}
    rss={}
    page=os.sysconf("SC_PAGE_SIZE")
    for entry in os.scandir("/proc"):
        if not entry.name.isdecimal():
            continue
        try:
            parts=(Path(entry.path)/"stat").read_text().rpartition(")")[2].split()
            pid=int(entry.name)
            parent=int(parts[1])
            rss[pid]=int(parts[21])*page
            edges.setdefault(parent,[]).append(pid)
        except (OSError,ValueError,IndexError):
            continue
    remaining=[initial]
    seen=set()
    total=0
    while remaining:
        pid=remaining.pop()
        if pid in seen:
            continue
        seen.add(pid)
        total+=rss.get(pid,0)
        remaining.extend(edges.get(pid,()))
    return total


def sandbox(command, config, candidate, inputs, results, *, argv=("/app/retailers","/app/results"),
            timeout=None, memory=None, extras=()):
    cpu_sel=sorted(os.sched_getaffinity(0))[:config["limits"]["cpu_cores"]]
    timeout=config["limits"]["graded_valid_invocation_seconds"] if timeout is None else timeout
    memory=config["limits"]["memory_bytes"] if memory is None else memory
    namespace=["bwrap","--unshare-user","--unshare-pid","--unshare-ipc","--unshare-uts",
               "--die-with-parent","--new-session","--cap-drop","ALL","--clearenv",
               "--proc","/proc","--dev","/dev","--tmpfs","/tmp",
               "--dir","/app","--dir","/etc","--dir","/home"]
    if os.geteuid()==0:
        namespace+=["--uid","1000","--gid","1000"]
    for name in ("/usr","/opt/codex/runtimes","/lib","/lib64","/bin","/etc/localtime","/etc/ld.so.cache"):
        path=Path(name)
        if path.exists():
            namespace+=["--ro-bind",name,name]
    runtime_dir=str(Path(os.path.realpath(os.sys.executable)).parent)
    for key,val in {
        "PATH":runtime_dir+":/usr/bin:/bin","HOME":"/home","LC_ALL":"C.UTF-8",
        "PYTHONDONTWRITEBYTECODE":"1","PYTHONHASHSEED":"831","OPENBLAS_NUM_THREADS":"1",
        "OMP_NUM_THREADS":"1","TZ":"UTC",
    }.items():
        namespace+=["--setenv",key,val]
    for src,dest,mode in (
        (candidate/"offerplan","/app/offerplan","--ro-bind"),
        (candidate/"docs","/app/docs","--ro-bind"),
        (inputs,"/app/retailers","--ro-bind"),
        (results,"/work","--bind"),
        *extras,
    ):
        namespace += [mode,str(src),dest]
    # Bind the parent under /work so E_ROOT cases can start with an absent result root.
    if argv==("/app/retailers","/app/results"):
        namespace+=["--bind",str(results/"results"),"/app/results"]
    def restrict():
        os.sched_setaffinity(0,cpu_sel)
        resource.setrlimit(resource.RLIMIT_CORE,(0,0))

    with network_filter() as guard,TemporaryFile() as out,TemporaryFile() as err,TemporaryFile() as info:
        cmd=namespace+["--info-fd",str(info.fileno()),"--seccomp",str(guard),"--chdir","/app","--",command,*argv]
        started=monotonic()
        proc=subprocess.Popen(cmd,pass_fds=(guard,info.fileno()),stdin=subprocess.DEVNULL,stdout=out,stderr=err,
                              start_new_session=True,preexec_fn=restrict)
        ready=None
        observed=0
        reason=None
        try:
            while proc.poll() is None:
                if ready is None and os.fstat(info.fileno()).st_size:
                    ready=monotonic()
                observed=max(observed,tree_memory(proc.pid))
                if observed>memory:
                    reason="memory"
                elif monotonic()-started>timeout:
                    reason="timeout"
                elif out.tell()>65536 or err.tell()>65536:
                    reason="diagnostic limit"
                if reason is not None:
                    try: os.killpg(proc.pid,signal.SIGKILL)
                    except ProcessLookupError: pass
                    proc.wait()
                    break
                sleep(.02)
        finally:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid,signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
        ended=monotonic()
        elapsed=ended-started
        if ready is None and os.fstat(info.fileno()).st_size:
            ready=ended
        out.seek(0);err.seek(0)
        return {"returncode":proc.returncode,"stdout":out.read(65537),"stderr":err.read(65537),
                "failure":reason,"elapsed_seconds":elapsed,
                "namespace_start_seconds":None if ready is None else ready-started,
                "post_namespace_execution_seconds":None if ready is None else ended-ready,
                "sampled_tree_rss_bytes":observed,"cpus":cpu_sel}
