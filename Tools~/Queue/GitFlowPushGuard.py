# IMPORTANT: This script must comply with GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsTechnicalTechnique.md
# and folder placement rules in GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsFolderStructureTechnique.md.
"""Install local main protection and recognize exact GitFlow push transactions."""

import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys
import uuid


MAIN = "refs/heads/main"
LEASE = "refs/heads/gameforge/integration-lease"
REQUESTS = "refs/heads/gameforge/queue/"
OBJECT_ID = re.compile(r"[0-9a-f]{40}")
REQUEST_ID = re.compile(r"request_[0-9a-f]{40}")
# Git LFS 3.7.1 default pre-push hook, with native line endings normalized to LF.
LFS_PRE_PUSH = "a52d0510d0f8c75e27852156ec6f7791f0d8ed65fc58fcc368dd1de0a60a1d74"
SKIP_DEFAULT_LFS = 3


def read_object(git, name, kind, limit=None):
    git.stdin.write(name.encode("ascii") + b"\n")
    git.stdin.flush()
    fields = git.stdout.readline().split()
    if len(fields) != 3 or fields[1] != kind or not OBJECT_ID.fullmatch(fields[0].decode("ascii")):
        raise ValueError("Unexpected Git object")
    size = int(fields[2])
    if size <= 0 or limit is not None and size > limit:
        raise ValueError("Unexpected Git object size")
    data = git.stdout.read(size)
    if len(data) != size or git.stdout.read(1) != b"\n":
        raise ValueError("Incomplete Git object")
    return data


def lease_metadata(git, commit, previous):
    if not OBJECT_ID.fullmatch(commit) or not OBJECT_ID.fullmatch(previous):
        raise ValueError("Invalid lease identity")
    headers = read_object(git, commit, b"commit", 9999).split(b"\n\n", 1)[0].splitlines()
    parents = [line[7:].decode("ascii") for line in headers if line.startswith(b"parent ")]
    trees = [line[5:].decode("ascii") for line in headers if line.startswith(b"tree ")]
    if parents != [previous] or len(trees) != 1 or not OBJECT_ID.fullmatch(trees[0]):
        raise ValueError("Lease is not a direct successor")
    path = b"100644 request.json\0"
    tree = read_object(git, trees[0], b"tree", len(path) + 20)
    if not tree.startswith(path) or len(tree) != len(path) + 20:
        raise ValueError("Lease tree is not metadata-only")
    data = json.loads(read_object(git, tree[len(path):].hex(), b"blob", 9999))
    if not isinstance(data, dict) or type(data.get("lease_protocol")) is not int or data["lease_protocol"] != 1:
        raise ValueError("Unknown lease protocol")
    return data


def approved_main(git, main, lease, requests):
    if len(main) != 1 or len(lease) != 1 or len(requests) != 1:
        return False
    _, candidate, _, _ = main[0]
    _, lease_commit, _, lease_parent = lease[0]
    _, request_commit, request_ref, _ = requests[0]
    request_id = request_ref[len(REQUESTS):]
    if not all(OBJECT_ID.fullmatch(oid) and oid != "0" * 40 for oid in (candidate, request_commit)):
        return False
    if not REQUEST_ID.fullmatch(request_id):
        return False
    metadata = lease_metadata(git, lease_commit, lease_parent)
    receipt = json.loads(read_object(git, request_commit + ":receipt.json", b"blob"))
    return (metadata.get("state") == "owned" and metadata.get("request") == request_id
            and isinstance(receipt, dict) and receipt.get("request") == request_id
            and receipt.get("main_commit") == candidate)


def check_push(content, check_default_lfs):
    rows = [line.split() for line in content.splitlines() if line.strip()]
    if any(len(row) != 4 for row in rows):
        print("GitFlow received malformed pre-push records; inspect the Git push.", file=sys.stderr)
        return 1
    main = [row for row in rows if row[2] == MAIN]
    lease = [row for row in rows if row[2] == LEASE]
    if not main and not (check_default_lfs and len(rows) == len(lease) == 1):
        return 0
    try:
        with subprocess.Popen(["git", "--no-replace-objects", "cat-file", "--batch"], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as git:
            try:
                if main:
                    requests = [row for row in rows if row[2].startswith(REQUESTS)]
                    if approved_main(git, main, lease, requests):
                        return 0
                else:
                    _, commit, _, previous = lease[0]
                    lease_metadata(git, commit, previous)
            finally:
                git.stdin.close()
                git.stdout.close()
    except (OSError, ValueError, subprocess.SubprocessError):
        if not main:
            return 0
    if main:
        print("GitFlow manages main. Submit the change to the queue.", file=sys.stderr)
        return 1
    try:
        attributes = subprocess.check_output(["git", "check-attr", "--cached", "filter", "lockable", "--", "request.json"],
                                             stderr=subprocess.DEVNULL, text=True).splitlines()
    except (OSError, subprocess.SubprocessError):
        return 0
    if attributes == ["request.json: filter: unspecified", "request.json: lockable: unspecified"]:
        return SKIP_DEFAULT_LFS
    return 0


def shell_hook(interpreter, previous, default_lfs):
    python = shlex.quote(Path(interpreter).as_posix())
    lfs_option = " --check-default-lfs" if default_lfs else ""
    return f'''#!/bin/sh
# GitFlow owns this pre-push wrapper. Read the installer journal before changing it.
case "$0" in
    */*|*\\\\*) hooks="HOOK_DIR" ;;
    *) hooks=. ;;
esac
updates=$(cat) || exit 1
printf '%s\\n' "$updates" | {python} -B "$hooks/gitflow-pre-push.py"{lfs_option}
decision=$?
case "$decision" in
    0) ;;
    3) [ {int(default_lfs)} -eq 1 ] && exit 0 ;;
    *) exit "$decision" ;;
esac
if [ {int(previous)} -eq 1 ]; then
    if [ -n "$updates" ]; then
        printf '%s\\n' "$updates" | "$hooks/pre-push.gitflow-previous" "$@"
    else
        "$hooks/pre-push.gitflow-previous" "$@" </dev/null
    fi
    exit $?
fi
exit 0
'''.replace("HOOK_DIR", "\x24{0%[\\\\/]*}").encode("utf-8")


def replace_file(path, content, mode):
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".pending")
    with temp.open("xb") as target:
        target.write(content)
        target.flush()
        os.fsync(target.fileno())
    temp.chmod(mode)
    os.replace(temp, path)


def hook_locations(q, root, common, *, hooks_path=None):
    if hooks_path is None:
        hooks_path = q.git(root, "rev-parse", "--path-format=absolute", "--git-path", "hooks")
    hooks = q.plain(hooks_path)
    if not hooks.is_relative_to(common) or hooks == common:
        raise q.QueueError("Select a repository-owned hooks directory for the push guard: " + str(hooks))
    return hooks, q.plain(hooks / "pre-push"), q.plain(hooks / "pre-push.gitflow-previous"), q.plain(hooks / "gitflow-pre-push.py")


def matches(q, path, expected_hash):
    return (path.is_file() and q.file_digest(path) == expected_hash) if expected_hash is not None else not path.exists()


def protection_error(q, cause, *, finish_install=False):
    error = q.QueueError(cause)
    next_action = ("Run install-push-guard with the reviewed configuration identity while the publisher is stopped."
                   if finish_install else "Preserve the hook and its journal for operator review.")
    error.diagnostic = dict(q.failure_diagnostic(error, "push_guard"), cause_code="push_guard_unverified",
                            cause=cause, next_action=next_action)
    return error


def planned_wrapper(q, hooks, plan):
    if not isinstance(plan, dict) or set(plan) != {"schema", "state", "hooks", "helper", "previous", "previous_mode", "default_lfs", "wrapper", "interpreter"}:
        raise protection_error(q, "The managed hook journal is malformed.")
    hashes = [plan["wrapper"], plan["helper"]]
    if plan["previous"] is not None:
        hashes.append(plan["previous"])
    if (not all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) for value in hashes)
            or not isinstance(plan["interpreter"], str) or type(plan["default_lfs"]) is not bool):
        raise protection_error(q, "The managed hook journal is malformed.")
    wrapper = shell_hook(plan["interpreter"], plan["previous"] is not None, plan["default_lfs"])
    if (plan["schema"] != 1 or plan["state"] not in {"prepared", "installed"} or plan["hooks"] != str(hooks)
            or q.digest(wrapper) != plan["wrapper"]):
        raise protection_error(q, "The effective hook directory or its journal changed.")
    return wrapper


def check_installed(q, hook, prior, helper, plan):
    if not (matches(q, hook, plan["wrapper"]) and matches(q, helper, plan["helper"])
            and matches(q, prior, plan["previous"]) and Path(plan["interpreter"]).is_file()):
        raise protection_error(q, "The installed push guard differs from its journal or its Python is missing.")


def require_installed(q, root, configuration, *, common_dir=None, hooks_path=None):
    """Check the effective local guard without installing or changing files."""
    if not configuration.get("push_guard_required"):
        return
    common = q.common(root) if common_dir is None else common_dir
    record = common / "gameforge_queue/push-guard.json"
    if not record.is_file():
        raise protection_error(q, "This publisher requires local main protection.", finish_install=True)
    plan = q.read_json(record)
    hooks, hook, prior, helper = hook_locations(q, root, common, hooks_path=hooks_path)
    planned_wrapper(q, hooks, plan)
    if plan["state"] != "installed":
        raise protection_error(q, "The local push guard installation is incomplete.", finish_install=True)
    check_installed(q, hook, prior, helper, plan)


def install(q, root, expected):
    """Install one repo-owned wrapper and retain the original hook as its chain."""
    common = q.common(root)
    control = common / "gameforge_queue"
    with q.exclusive(control / "service.lock"), q.exclusive(control / "processor.lock"):
        if q.digest(q.configuration(root)) != expected:
            raise q.QueueError("The reviewed publisher configuration changed before installing the push guard.")
        hooks, hook, prior, helper = hook_locations(q, root, common)
        record = control / "push-guard.json"
        content = q.plain(Path(__file__)).read_bytes()
        plan = q.read_json(record) if record.is_file() else None
        if plan is None:
            if prior.exists() or helper.exists():
                raise q.QueueError("Preserve the existing push-guard files; no matching installation journal was found.")
            original = hook.read_bytes() if hook.is_file() else None
            original_hash = q.digest(original) if original is not None else None
            default_lfs = original is not None and q.digest(original.replace(b"\r\n", b"\n")) == LFS_PRE_PUSH
            wrapper = shell_hook(sys.executable, original is not None, default_lfs)
            plan = dict(schema=1, state="prepared", hooks=str(hooks), helper=q.digest(content),
                        previous=original_hash, previous_mode=stat.S_IMODE(hook.stat().st_mode) if original is not None else None,
                        default_lfs=default_lfs, wrapper=q.digest(wrapper), interpreter=sys.executable)
            q.durable(record, plan)
        else:
            wrapper = planned_wrapper(q, hooks, plan)
            if plan["state"] == "installed":
                check_installed(q, hook, prior, helper, plan)
                return dict(state="already_installed", hook=str(hook), hook_sha256=plan["wrapper"])
            if q.digest(content) != plan["helper"]:
                raise q.QueueError("Resume the pending push guard installation with the original runner.")
        current = q.file_digest(hook) if hook.is_file() else None
        if current not in (plan["previous"], plan["wrapper"]):
            raise q.QueueError("The existing pre-push hook changed while protection was being installed.")
        hooks.mkdir(parents=True, exist_ok=True)
        if helper.exists() and not matches(q, helper, plan["helper"]):
            raise q.QueueError("The push-guard helper changed during installation.")
        if not helper.exists():
            replace_file(helper, content, 0o644)
        if plan["previous"] is not None and not prior.exists() and current == plan["previous"]:
            replace_file(prior, hook.read_bytes(), plan["previous_mode"])
        if not matches(q, prior, plan["previous"]):
            raise q.QueueError("Cannot verify the preserved original pre-push hook.")
        if current != plan["wrapper"]:
            if (q.file_digest(hook) if hook.is_file() else None) != current:
                raise q.QueueError("The pre-push hook changed before activation.")
            replace_file(hook, wrapper, 0o755)
        q.durable(record, dict(plan, state="installed"))
        return dict(state="installed", hook=str(hook), hook_sha256=q.file_digest(hook), original_preserved=plan["previous"] is not None)


if __name__ == "__main__":
    sys.exit(check_push(sys.stdin.read(), sys.argv[1:] == ["--check-default-lfs"]))
