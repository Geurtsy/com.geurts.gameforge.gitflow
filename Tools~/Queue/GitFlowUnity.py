# IMPORTANT: This script must comply with GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsTechnicalTechnique.md
# and folder placement rules in GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsFolderStructureTechnique.md.
"""Supported silent native Unity adapters; no live-project edits or player builds."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as xml

from GitFlowQueue import QueueError, durable, plain, file_digest
from GitFlowProcess import child_process, process_run
import GitFlowQueue as queue
from GitFlowFolderMetadata import begin_native, finish_native


def qualifier_workers(compatibility_version, logical_cpus):
    """Request twelve workers where the installed stable qualifier supports the option."""
    if (logical_cpus or 1) < 16:
        return None
    version = re.fullmatch(r'([0-9]+)\.([0-9]+)\.([0-9]+)', compatibility_version or '')
    if version and tuple(map(int, version.groups())) >= (0, 5, 0):
        return 12
    return None


def retain_qualification_diagnostics(evidence, private, assemblies, run, candidate, report_sha256):
    """Keep exact failing diagnostic lines in owner evidence without copying private compiler inputs."""
    pattern = re.compile(r'\b(?:warning|error)\s+[A-Z]+\d+\s*:', re.I)
    reported = []
    for assembly in assemblies:
        count = assembly.get('diagnosticCount')
        if type(count) is not int or count < 1:
            continue
        record = dict(assembly=assembly.get('assembly', 'unknown'), expected=count, diagnostics=[], status='unavailable')
        reported.append(record)
        source = assembly.get('copiedResponse')
        if not isinstance(source, str):
            continue
        response = Path(source)
        if response.name != 'qualification.rsp' or response.parent.parent != private:
            continue
        try:
            raw = plain(response.with_name('compiler.log')).read_bytes()
        except (QueueError, OSError, ValueError):
            continue
        lines = [line for line in raw.decode('utf-8-sig', errors='replace').splitlines() if pattern.search(line)]
        record.update(diagnostics=lines, compiler_log_sha256=queue.digest(raw),
                      status='complete' if len(lines) == count else 'incomplete')
    if reported:
        durable(evidence / 'compiler-qualification-diagnostics.json',
                dict(run=run, candidate=candidate, private_report_sha256=report_sha256, assemblies=reported))


def verify_version_proof(evidence, root, version, run=None):
    proof = queue.read_json(evidence / 'version-proof.json')
    if (proof.get('protocol') != 1 or proof.get('version') != version or plain(proof.get('project', '')) != root
            or run is not None and (type(proof['protocol']) is not int or proof.get('run') != run
                                    or proof.get('api') != 'PlayerSettings.bundleVersion')):
        raise QueueError('Native version proof does not match this exact publisher project and assigned version.')


def run_joined(command, root, output, deadline, arguments, evidence, prepare_candidate, cancelled=None):
    """Wait for the native stamp and permit only a real candidate commit from the controller."""
    with child_process(command, cwd=root, stdout=output, stderr=output, stdin=subprocess.DEVNULL) as child:
        def remaining_time():
            if cancelled is not None and cancelled.is_set():
                raise RuntimeError('Owned process cancelled after its publication lease was lost.')
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(command, 0)
            return remaining

        while not (evidence / 'version-proof.json').is_file():
            remaining_time()
            if child.poll() is not None:
                raise QueueError('Unity stopped before providing the joined native version proof.')
            time.sleep(0.2)
        remaining_time()
        verify_version_proof(evidence, root, arguments.version, arguments.run)
        candidate = prepare_candidate(deadline)
        if (not isinstance(candidate, str) or not re.fullmatch('[0-9a-f]{40}', candidate)
                or queue.git(root, 'cat-file', '-t', candidate) != 'commit'):
            raise QueueError('The controller did not supply an exact committed candidate for joined compilation.')
        if child.poll() is not None:
            raise QueueError('Unity stopped before receiving the joined candidate permit.')
        remaining_time()
        durable(evidence / 'joined-candidate.json', dict(protocol=1, run=arguments.run,
                version=arguments.version, candidate=candidate))
        while True:
            remaining = remaining_time()
            try:
                return child.wait(timeout=min(0.5, remaining) if cancelled is not None else remaining), candidate
            except subprocess.TimeoutExpired:
                if cancelled is None:
                    raise


def execute(arguments, *, prepare_candidate=None, timeout=7200, cancelled=None):
    """Run the required native action and full compiler qualifier with an optional version handoff."""
    candidate = arguments.candidate if arguments.action != 'synchronize-version' else None
    if prepare_candidate is not None and (arguments.action != 'compile-project' or candidate is not None
            or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', arguments.version or '')
            or not re.fullmatch('[0-9a-f]{32}', arguments.run or '')):
        raise QueueError('Joined compilation requires an assigned version, a fresh run and a controller commitment.')
    deadline = time.monotonic() + timeout
    root, editor, evidence = plain(arguments.repository), plain(arguments.unity), plain(arguments.evidence)
    if not editor.is_file():
        raise QueueError('Configured Unity Editor is unavailable.')
    if arguments.action == 'compile-project' and (evidence == root or evidence.is_relative_to(root)):
        raise QueueError('Full compiler evidence must be outside the project; select the publisher workspace Evidence folder.')
    evidence.mkdir(parents=True, exist_ok=True)
    outputs = ['Unity.log', 'compilation.json', 'result.json', 'version-proof.json', 'Results.xml']
    if prepare_candidate is not None:
        outputs.extend(['joined-candidate.json', 'version-proof.json.pending'])
    if any((evidence / name).exists() for name in outputs):
        raise QueueError('Native evidence output already exists. Preserve it and select a fresh invocation folder.')
    log = evidence / 'Unity.log'
    command = [str(editor), '-batchmode', '-nographics', '-nosound', '-projectPath', str(root), '-logFile', str(log)]
    if arguments.action == 'synchronize-version':
        command.extend(['-quit', '-executeMethod', 'Geurts.GameForge.GitFlow.Editor.GitFlowNativeGate.SynchronizeVersion',
                        '-gitFlowVersion', arguments.version, '-gitFlowEvidence', str(evidence), '-gitFlowVersionProofProtocol', '1'])
    elif arguments.action == 'compile-project':
        method = 'StampAndCompile' if prepare_candidate is not None else 'BeginCompilation'
        command.extend(['-executeMethod', 'Geurts.GameForge.GitFlow.Editor.GitFlowNativeGate.' + method,
                        '-gitFlowEvidence', str(evidence), '-gitFlowRun', arguments.run, '-gitFlowCompilationProtocol', '1'])
        if prepare_candidate is None:
            command.extend(['-gitFlowCandidate', candidate])
        else:
            command.extend(['-gitFlowJoinedProtocol', '1', '-gitFlowVersion', arguments.version,
                            '-gitFlowVersionProofProtocol', '1'])
    else:
        if not arguments.test_filter:
            raise QueueError('Select the project-owned required test filter before configuring publication.')
        command.extend(['-runTests', '-testPlatform', arguments.test_platform, '-testFilter', arguments.test_filter,
                        '-testResults', str(evidence / 'Results.xml')])
    native_started = time.monotonic()
    metadata = begin_native(queue, root, editor)
    try:
        with (evidence / 'process.log').open('wb') as output:
            if prepare_candidate is None:
                returncode = process_run(command, cwd=root, stdout=output, stderr=output,
                                         timeout=max(1, deadline - time.monotonic())).returncode
            else:
                returncode, candidate = run_joined(command, root, output, deadline, arguments, evidence,
                                                   prepare_candidate, cancelled=cancelled)
    except subprocess.TimeoutExpired:
        # process_run has stopped its owned child tree before raising this timeout.
        finish_native(queue, metadata, editor, 'timed_out')
        raise
    finish_native(queue, metadata, editor, returncode)
    native_seconds = time.monotonic() - native_started
    if not log.is_file():
        raise QueueError('Unity did not complete successfully; inspect retained Unity.log and process.log.')
    text = log.read_text(encoding='utf-8-sig', errors='replace')
    diagnostics = [line for line in text.splitlines() if re.search(r'\b(?:warning|error)\s+[A-Z]+\d+|shader (?:warning|error)|scripts have compiler errors|compilation failed|Asset .*\.(?:cs|asmdef|asmref|dll|shader|compute|uxml|uss) has no meta file.*immutable folder', line, re.I)]
    if diagnostics:
        existing = json.loads((evidence / 'diagnostics.json').read_text(encoding='utf-8-sig')) if (evidence / 'diagnostics.json').exists() else {}
        durable(evidence / 'diagnostics.json', dict(existing, complete_matching_diagnostics=sorted(set(diagnostics + existing.get('complete_matching_diagnostics', []))), full_log_sha256=file_digest(log)))
        raise QueueError('Compiler warning/error in the complete Unity log; required gate failed.')
    if returncode:
        raise QueueError('Unity did not complete successfully; inspect retained Unity.log and process.log.')
    if arguments.action == 'synchronize-version':
        verify_version_proof(evidence, root, arguments.version)
    if arguments.action == 'run-tests':
        report = xml.parse(evidence / 'Results.xml').getroot()
        if (report.attrib.get('result') != 'Passed' or int(report.attrib.get('failed', '0')) != 0
                or int(report.attrib.get('skipped', '0')) != 0 or int(report.attrib.get('passed', '0')) < 1):
            raise QueueError('Required native tests did not all pass, or no tests ran.')
        durable(evidence / 'result.json', dict(run=arguments.run, candidate=candidate, status='passed',
                warnings=0, errors=0, skipped=0, tests=int(report.attrib['passed'])))
    elif arguments.action == 'compile-project':
        report = json.loads((evidence / 'compilation.json').read_text(encoding='utf-8-sig'))
        if (report.get('full_script_rebuild_requested') is not True or report.get('pipeline_started') is not True
                or report.get('expected_assemblies', 0) < 1 or report.get('run') != arguments.run or report.get('candidate') != candidate
                or report.get('observed_warnings') != 0 or report.get('observed_errors') != 0):
            raise QueueError('Native compilation callback did not prove a full script rebuild.')
        compatibility = plain(report.get('compatibility_package_root', ''))
        package = json.loads((compatibility / 'package.json').read_text(encoding='utf-8-sig'))
        qualifier = compatibility / 'Tools~' / 'qualify_compilers.py'
        if (package.get('name') != 'com.geurts.gameforge.compatibility' or package.get('version') != report.get('compatibility_version')
                or not qualifier.is_file()):
            raise QueueError('Native compilation did not identify the required installed compiler qualifier.')
        # Compiler copies can contain licensed derived binaries. Keep them outside the flat portable gate artifacts.
        private = evidence.with_name(evidence.name + '.compiler-private')
        private_log = plain(evidence.with_name(evidence.name + '.compiler-private-process.log'))
        if private_log.exists():
            raise QueueError('Private compiler process evidence already exists; select a fresh invocation folder.')
        qualifier_before = qualifier.stat()
        qualification_started = time.monotonic()
        available_cpus = getattr(os, 'process_cpu_count', os.cpu_count)()
        workers = qualifier_workers(package['version'], available_cpus)
        qualification_command = [sys.executable, str(qualifier), '--project', str(root), '--unity-editor', str(editor),
                                 '--destination', str(private)]
        if workers is not None:
            qualification_command.extend(['--workers', str(workers)])
        with private_log.open('xb') as output:
            qualified = process_run(qualification_command, cwd=root, stdout=output, stderr=output,
                                timeout=max(1, deadline - time.monotonic()), cancelled=cancelled)
        qualification_bytes = (private / 'qualification.json').read_bytes()
        qualification = json.loads(qualification_bytes.decode('utf-8-sig'))
        report_sha256 = queue.digest(qualification_bytes)
        assemblies = qualification.get('assemblies', [])
        qualifier_after = qualifier.stat()
        qualifier_unchanged = (qualifier_before.st_size, qualifier_before.st_mtime_ns) == (
            qualifier_after.st_size, qualifier_after.st_mtime_ns)
        complete = (qualified.returncode == 0 and qualification.get('passed') is True
                and qualification.get('diagnosticPolicyVersion') == 'native-default-diagnostics-v1'
                and qualification.get('inputsUnchanged') is True and qualification.get('diagnosticPolicyCopiesUnchanged') is True
                and qualification.get('nativeResponseCount', 0) > 0 and len(assemblies) == qualification['nativeResponseCount']
                and (workers is None or qualification.get('parallelWorkers') == min(workers, len(assemblies)))
                and all(item.get('exitCode') == 0 and item.get('diagnosticCount') == 0 for item in assemblies)
                and qualifier_unchanged)
        durable(evidence / 'compiler-qualification.json', dict(run=arguments.run, candidate=candidate,
                status='passed' if complete else 'failed', diagnostic_policy_version=qualification.get('diagnosticPolicyVersion'),
                assemblies=len(assemblies), diagnostics=sum(item.get('diagnosticCount', 0) for item in assemblies),
                inputs_unchanged=qualification.get('inputsUnchanged'), policy_copies_unchanged=qualification.get('diagnosticPolicyCopiesUnchanged'),
                qualifier_observation=dict(size=qualifier_before.st_size, modified_ns=qualifier_before.st_mtime_ns,
                                           unchanged=qualifier_unchanged),
                qualifier_sha256=file_digest(qualifier), private_report_sha256=report_sha256,
                duration_seconds=time.monotonic() - qualification_started,
                parallel_workers=qualification.get('parallelWorkers', 1),
                private_evidence_scope='Owner-local sibling folder; source/reference inventory and derived binaries are not portable artifacts.'))
        if not complete:
            retain_qualification_diagnostics(evidence, private, assemblies, arguments.run, candidate, report_sha256)
            raise QueueError('Unsuppressed full compiler qualification failed; preserve the private owner evidence before retrying.')
        durable(evidence / 'result.json', dict(run=arguments.run, candidate=candidate, status='passed', warnings=0, errors=0, skipped=0,
                full_script_rebuild=True, native_report_sha256=file_digest(evidence / 'compilation.json'), full_log_sha256=file_digest(log),
                native_compilation_seconds=native_seconds,
                compiler_qualification_seconds=time.monotonic() - qualification_started,
                compiler_qualification_sha256=file_digest(evidence / 'compiler-qualification.json')))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['synchronize-version', 'compile-project', 'run-tests'])
    parser.add_argument('--repository', required=True)
    parser.add_argument('--unity', required=True)
    parser.add_argument('--evidence', required=True)
    parser.add_argument('--version')
    parser.add_argument('--run')
    parser.add_argument('--candidate')
    parser.add_argument('--test-filter')
    parser.add_argument('--test-platform', choices=['EditMode', 'PlayMode'], default='EditMode')
    try:
        execute(parser.parse_args())
    except Exception as error:
        print(type(error).__name__ + ': ' + str(error))
        sys.exit(1)
