# GitFlow supported automation contract

Read [Validation.md](Validation.md) for evidence and limits.

## Ownership verification recovery

Transient failures of the remote `ls-remote`/exact-object `fetch` reads restart verification once within the 90-second read allowance. A retried ref query may use up to 45 seconds after a ref timeout. Verify a locally available object by its exact authenticated remote identity before using lease metadata. Fetch that exact object only if it is missing. The retry re-observes the exact expected child and owner; it does not repeat a push, sleep, extend the previous ownership deadline, accept a successor as current ownership or weaken atomic fencing. A recovered read retains `verification_<child>.json` with both observations and the original error.

If both reads fail during a heartbeat, the old owner is permanently fenced and its native child tree is stopped/restored through existing containment. `serve` may retain an automatic continuation only after the heartbeat has stopped, the candidate is clean and its HEAD/index match the recorded validating request. It journals the original request/control/source/candidate, configuration and failed owner. The same service remains alive with bounded backoff; a new lease must observe the unchanged remote record for its normal recorded duration before takeover (600 seconds for new owners, or the supported older record's full 180/1800 seconds). Access failures reset observations and show `waiting_for_access`; healthy owners reset takeover observations. No remote timestamp, missing PID or exception grants early takeover.

An ordinary publisher pass retries the first remote-read failure after 15 seconds. Repeated failures wait 60 seconds until an idle pass or completed delivery restores normal polling. Ownership recovery keeps its own timing and applies the same lease observation and write fencing.

While continuing an interrupted request, the publisher reads that exact request ref to reconcile its state before resuming the guarded processor pass.

The final integrated request and released lease publish in one atomic Git push. A new owner may already hold the lease by readback. The publisher verifies the release in that owner's ancestry and verifies the exact request ref before reporting confirmation. After an uncertain finalization the old owner stops writing. The consumer checkout still requires the exact integrated receipt and unchanged required gate evidence.

After fresh ownership is acquired, the original candidate runs the unchanged required gates and retains its version, source, attempts and original repair budget. Successful integration returns the service to all-request processing. This is deterministic publisher recovery and invokes no repair model. Configuration, source/index drift, changed request controls, malformed or unknown owners and uncertain delivery writes remain actionable blocks.

### Validation after an unexpected Windows publisher exit

The Windows task has a five-minute trigger alongside sign-in and error restart settings. Duplicate launches are suppressed while the publisher is running. Periodic launches respect an intentional stop and preserve failed requests for explicit continuation. An operator-reviewed Windows `serve` writes a local checkpoint for an exact validating request and records each gate's declared session outputs before its contained process starts. After the replacement takes the local ownership locks, it waits for the complete unchanged remote lease interval and rechecks the original control and base main under the new lease. The replacement reruns the required gates against the exact candidate and assigned version. The interruption itself makes no repair-model call.

For an interrupted Windows gate, the replacement can restore the committed originals of the declared existing outputs after checking the workspace HEAD, index, Git blob identities and exact invocation. It archives the interrupted bytes under the original request's local evidence before restoring them. Unknown changes, missing evidence, different HEAD/index and a recorded gate failure require review. A stopped publisher retains its intentional stop marker and follows the normal operator resume procedure.

Before native versioning changes tracked files, a reviewed Windows publisher saves the merged HEAD, raw Git index identity, assigned version, original request control, and the originals of declared tracked outputs. A replacement waits out the unchanged lease, verifies the same preparing request, base main and source ancestry, archives temporary bytes, and restores those originals before versioning again. A configured package overlay participates in the same restoration. The required checks still run for the freshly stamped exact candidate. Local index drift, unrelated work, changed evidence or a recorded native failure require review.

A reviewed Windows publisher can also recover a validating commit saved locally just before the checkpoint push. The remote request must still advertise that commit's exact preparing parent. The replacement checks the saved request transition, artifacts, source and base ancestry, version, and clean candidate before pushing the same checkpoint under a fresh lease and running all required gates.

### Shorter ownership timing and adoption

New owners advertise a 600-second lease. A lease-only heartbeat is due 30 seconds after the last verified lease write, including an atomic publication that also renewed it. Routine ownership commands use a 20-second bound. The initial claim and lease-only heartbeat pushes may each use up to 75 seconds. A lease-only heartbeat starts earlier when needed to reserve time for lease commit preparation, transport and verification within the current lease. A delivery/object-transfer command retains its full 300-second allowance. Before a write the owner reserves both that command and verification under its current monotonic deadline. If a live owner needs more reserve, it first publishes and verifies a heartbeat before constructing the delivery child. Expired/fenced owners cannot renew. Object-transfer reserve is checked separately; deadline checks after preparation/transfer and verification remain mandatory.

GitFlow fences an unconfirmed initial claim and preserves its exact object, attempt and any verification evidence. This covers a push deadline, a push error followed by the exact attempted child, and an unavailable remote read during claim reconciliation or verification. The background service reobserves the remote with a fresh owner on its normal polling interval. A landed claim requires the full unchanged-object observation window. Request processing begins only after confirmed ownership. A push rejection with an unchanged prior ref remains an operator-visible failure.

Named heartbeat continuations poll with 10-second bounded backoff. When an unchanged lease has less time remaining than the next scheduled poll, the publisher rechecks at the end of that window, rounded up to a whole second. Ordinary idle polling is unchanged. Takeover still requires the exact unchanged remote object for its full recorded duration. GitFlow uses the local monotonic clock for that wait. Existing supported 180- and 1800-second records retain their full recorded windows. New 600-second records require GitFlow 0.12.0 or newer on every participating publisher; older readers refuse that unknown timing instead of guessing. Stopped-owner adoption can immediately use new durations after the preceding owner released. It never shortens a live older lease.

The Python publisher may be installed from an exact published Git checkout independently of a game's Unity package. With the local service/native descendants stopped and shared ownership released, run that checkout's complete `Tools~/Queue/GitFlowQueue.py` with `--repository <configured-controller> upgrade-runner --operator --expected-configuration <reviewed-identity>`. The existing API journals both configurations and copies the complete immutable family into the same publisher root. Preserve the original game candidate/index, model, clocks, scopes and checks. This tool-only action neither installs a Unity package nor clears a failed game check. Editor clients and other publishers need the matching supported package before operating the new timing cohort; consumer package changes retain their separate native UPM and game-queue workflow.

An unsuppressed compiler qualification failure supplies exact compiler diagnostic lines to repair in the owner-local invocation’s compiler-qualification-diagnostics.json. The file records the run, candidate, qualifier report hash, assembly and log hash. An unverified log is marked unavailable. Private response files and compiler binaries remain in the qualifier’s private folder. Mandatory compilation still rejects diagnostics.

## Automatic Unity metadata recovery

With automatic repair enabled, the controller can commit missing folder sidecars created by its owned Unity invocation before a code-repair model is called. When the policy names a Unity Editor, it discovers tracked Unity projects and missing sidecars for nonempty tracked folders under `Assets/_Project` and `Assets/_Generated`. Vendor/plugin/protected tool/cache roots, tracked metadata, ignored paths, empty/untracked folders and pre-existing untracked files are excluded. `repair.native_folder_metadata: false` opts out of folder recovery. Native C# sidecars are eligible when an ordinary script under those first-party roots was added between the exact current main and combined candidate. The script sidecar must be absent before the configured Unity invocation and match the native GUID and exact staged bytes. This deterministic path works when model repair is disabled. Set `repair.native_script_metadata: false` to opt out of script recovery.

The controller records exact HEAD/index, subtree membership, configured Editor and absent-before paths in an invocation-bound plan. The paired native adapter records newly created sidecars only after its Unity child stops, even when compilation fails or times out. It retains exact native bytes/GUIDs and never generates GUIDs. The controller checks that plan/proof, raw bytes, ordinary paths, unique noncolliding GUIDs, tracked changes and complete untracked membership still match before staging only those sidecars. Unknown files, malformed/stale proofs, changed source/index, links and collisions remain actionable; they do not trigger paid repair for provenance problems. Unsupported native wrappers without this proof remain blocked.

Metadata recovery is not compiler success. On native version failure, the publisher retains diagnostics and archives changed bytes from declared existing version outputs. It restores only those exact original tracked files before source repair. Safe restoration requires unchanged HEAD and index. An approved correction can then rerun native versioning and the same required gates. A gate-time metadata commit invalidates the old candidate result and reruns every required gate on the new commit, without another version or a model call. Original request/source/history and the original repair clock remain intact. Native proofs and recovery counts are retained for inspection. The unchanged full zero-warning/zero-error checks remain required for code and assets.

Install the complete published runner/native family, then use the stopped-owner runner-adoption procedure. Older controllers invoking the newer native adapter without the plan environment keep their prior behavior; a new controller requires matching native provenance and never invents a fallback report. No managed documentation content update or unrelated project update is implied.

## Additive cursor scene conflicts

The publisher can retain published scene fields and apply one incoming texture reference with a matching Vector2 cursor hotspot. A simultaneous conflict in one first-party script can be recovered when its conflicting incoming hunk consists only of the matching serialized field declarations. The publisher keeps the exact source ancestry, verifies both fields in the reopened Unity scene and checks that no additional scene bytes changed. Unproven or competing edits remain actionable. The final configured checks run for the resulting merge.

The native Editor also handles the retirement of one adjacent cursor reference and its Vector2 hotspot when the submitted scene exclusively removes those two unchanged fields. The compiled component must lack both fields. The publisher verifies the exact scene after saving and reopening it, including adjacent additions from the published side. The receipt binds the compiled authoring tree through validation and later recovery. Published verification reads native recovery proof files with the portable receipt and other gate evidence in a bounded batch, and checks each proof digest. Source conflicts and competing changes remain available for operator recovery.

## Derived integer asset conflicts

Publish the project-owned registration at ProjectSettings/GitFlowDerivedIntegerAssets.json in the Unity root after upgrading the configured publisher. A submitted change cannot enable native authoring or change an existing registration during the same conflict. Each entry selects a first-party .asset, one integer field in a uniquely keyed array row, an assembly and an integer const field, and an inclusive value range.

```json
{
  "schema": 1,
  "assets": [{
    "asset": "Assets/_Project/Data/Protocol.asset",
    "array": "_messages",
    "key": "Operation",
    "keyValue": 4,
    "field": "MaximumBytes",
    "assembly": "Assembly-CSharp",
    "constantType": "Game.Protocol",
    "constantField": "MaximumSnapshot",
    "minimum": 1,
    "maximum": 65535
  }]
}
```

The publisher verifies three regular file stages and a single changed integer line on the registered row. For an asset-only conflict it calls the configured licensed Unity Editor directly. When other source files conflict, the existing isolated repair and independent review finish first. The controller protects the asset from proposed edits, restores the published asset as the native authoring baseline, and asks Unity to read the constant from the combined source. It saves and reimports the selected asset, checking its complete bytes for exactly the registered integer change.

The native request, saved value, source tree and asset digest are retained in the receipt. The publisher checks the committed asset after the required gates and during published recovery. The staged authoring tree allows only the existing declared version outputs to differ from the final candidate. Unregistered assets and unsupported conflicts follow the existing repair path. A licensing failure in the publisher Editor or unexpected native changes leaves the original conflict and evidence available for review. The separate required compilation and qualification policy applies to the resulting merge.

## Documentation-only queue changes

Compilation gates default to code-only applicability. The processor examines the complete merged change before version assignment, independently of the submission title. Only regular, non-executable UTF-8 `.md`/`.txt` files under root `Docs/` or `Documentation~/`, and root `README.md`/`CHANGELOG.md`, qualify. Nested Unity `Docs/`/`Documentation~/` require a tracked `ProjectSettings/ProjectVersion.txt` in both revisions. Imported assets, code, packages, configuration, binary/link/mode changes, unknown paths and mixed changes run full validation. A rename is checked as its deletion and addition.

Native versioning still runs. Only the declared text version and a byte-verified `bundleVersion`-only native PlayerSettings change may accompany documentation; other changes fall back to full validation. Repaired candidates use normal gates. Receipts say `not_applicable`, never compiler passed, and retain exact base/documentation/final candidates, paths, policy and version proof. Published-receipt recovery rechecks that portable proof.

Existing final/specialist checks remain required by default. A project may explicitly mark a check `code_only: true` if it has no documentation responsibility; `code_only: false` always runs it. `documentation_only: false` disables this route for a project whose build consumes documentation. While the service and shared owner are stopped, use `set-documentation-checks --operator --expected-configuration <reviewed-identity> --check <exact-name>` once per code-only check. Omitted checks remain required for documentation too. This changes applicability only; commands, diagnostic assertions, timeouts, scope and repair budgets remain intact.

Code, mixed and unknown changes still require complete zero-warning/zero-error native compilation and qualification. Documentation checks, when configured, remain required. This route does not certify a new Unity build or reuse an old report as a newly executed check.

## Faster compiler verification

Native session originals use bounded native Git batches with the same per-path clean filters and committed blob checks. Capture rechecks raw originals, HEAD and index before any child launch; unknown or concurrent edits remain failures. For code, mixed or unknown changes, full native script rebuilds and complete default-diagnostic qualification remain required. Native results record compilation and qualification durations, with the qualifier worker count when supplied by the installed Compatibility owner. No result cache, warning exclusion or skipped assembly is introduced.

A single Windows Unity 6000.6.8f1 serial-then-parallel comparison on the same stopped candidate checked 107 assemblies and 6317 unique inputs with zero diagnostics and identical compiler arguments. Qualification took 314.12s versus 106.73s; native original capture took 81.62s versus 4.82s for 213 files with identical manifests. Filesystem warmth and host load may affect timing; this does not measure a whole Unity rebuild or guarantee every queue request duration.

## Faster failure recovery

A completed rejected heartbeat with no other publication targets receives exact-object/owner readback under the previous monotonic deadline. If the child already landed, verify it without another push; if the exact held parent remains, retry the same child once with a full write reserve. A moved owner, second rejection, timeout, late verification, release or delivery/control publication failure still fences the owner. The protocol-1 lineage and timing remain compatible; durable heartbeat receipts retain the rejection, readback and verification. This is no general Git/network retry loop.

An operator may declare exact tracked native session-output paths in each gate's `session_outputs` list using `GitFlowQueue.set_native_session_outputs(root, expected_configuration, check_name, paths)`. Call only while local owners have stopped and the shared owner is released. Declare only known native-owned session settings/cache outputs, never authored gameplay, assets or validation code. No globs or implicit discovery apply. Before launch the surviving parent saves complete originals and their hashes as flat gate artifacts; after child completion/cancellation it restores those exact known bytes. HEAD/index changes, deletion, reparse replacement or unknown source remain blocking and preserved. Existing policies without this declaration retain their previous behavior. A whole publisher crash still needs stopped-owner recovery from the retained originals; this mechanism handles child cancellation, not machine/process resurrection.

Use `set-repair-model --operator --expected-configuration <reviewed-identity> --model <configured-model> --effort high` through the installed CLI after stopping the publisher and verifying a released shared owner. The operation checks the signed-in local model catalogue, journals both configurations and preserves gates, fallback order, candidate, history and original repair clocks. Provide `--codex-executable <absolute-path>` to explicitly set the program on a previously unconfigured runner. Selecting a model preserves the current enablement policy. Supply `--enable-repair` only when the user expressly authorizes bounded source repair. The command preserves the zero-warning gate and rejects an unavailable model/effort without substitution. Lower effort can reduce latency but is not a fixed duration promise; independent artifact review and final gates remain required. Repair itself has no per-call shortcut timeout beyond the original overall budget.

## Choose the relevant surface

- Human workflow: open Tools > Geurts Game Forge > GitFlow. The Help button and GitFlow Help menu render the installed QueueLocalChanges.md guide inside Unity. Opening help performs no queue or model action.
- New reusable queue: GitFlowBrick.Host owns local preferences and explicit host operations. UI controls use this same service. Opening the window, model selection and module enable start no queue job, inference or package update.
- Legacy observation: GitFlowBrick.Service remains the bounded read-only GitFlowInspection. The lower legacy viewer uses refs/heads/codex/queue; it is separate from the new gameforge queue protocol. Its God operation is inspect_queue. It cannot submit or operate a legacy processor.

## Queue console and selected repository

Queue records now render as grouped read-only GUI fields. All controls use the same bounded/redacted projection as the supported result formatter. Field grouping is presentation only; identities, queue records, policies, authentication and publisher behavior are unchanged. Exact identifiers remain selectable; timestamps display their recorded offset. Empty collections and display omissions remain explicit.

Read [QueueConsole.md](QueueConsole.md) for explicit modern pages, selected-repository setup, coverage/freshness, safe evidence and legacy non-adoption. Modern inspect now defaults to 16 requests in a temporary bare store, with explicit partial/unavailable results. Opening and repainting remain offline. Validation used a disposable local queue; no production queue action was taken.

## Prerequisites and lifecycle

God is the only mandatory Forge brick. Use the exact dependency minimums in package.json, licensed Odin Inspector and Quantum Console, Git for Windows, and explicitly selected native Python 3.10 or newer. This candidate's native process containment is verified on Windows only. Model features additionally require installed local Codex and its existing sign-in. No credentials are stored in project settings and no API-key backend is provided.

GitFlowBrick.Host is null while unavailable. Load/Save use God's validated BrickSettingsStore. Preferences contain only paths, repository/remote, capture scope, model and effort. Stopping the brick cancels its own bridge requests; the explicitly started background publisher is independent. Await methods, observe failures, and never block Unity's main thread. A serial bridge refuses overlapping operations.

## Commit saved changes before submission

Default submission creates a normal local Git commit first, then queues that exact source. The current branch advances and included staged/unstaged/deleted/nonignored new files become committed. Native Git owns locks, identity, configured hooks and signing. No reset, stash, forced ignored-file addition, direct-main push or second Unity clone occurs. The publisher still owns final versioning, required checks, shared-main publication and synchronization.

`submit --title "Meaningful title" --size patch --summary "Actual change"` commits all saved nonignored changes in the Git repository by default. Optional repeated `--scope Assets/MyGame` uses the scoped capture inventory instead. `submit --committed-only` explicitly retains the previous clean-already-committed behavior. The Python API is `submit(root, remote, title, size, summary, dependencies=(), scopes=None, committed_only=False)`. Low-level `submit_source` still accepts an exact existing commit and never invents local edits.

The Unity Queue local changes action saves included dirty assets through AssetDatabase.SaveAssetIfDirty, prompts only for included modified scenes, and refuses untitled scenes, unsaved Prefab Mode work, Play Mode, imports or compilation. Its existing CaptureScope selects eligible task-owned files and Unity companions; generated/vendor/validation/tool folders and queue-owned versions/manifests remain excluded in that scoped route. Outside-scope staging and saved/unsaved work remain untouched. No CLI action saves Editor memory.

`Host.ExecuteQueueAsync(preferences, ["queue-local-changes", "--scope", "Assets/MyGame", "--title", "Meaningful title", "--summary", "Actual change"], timeoutSeconds, cancellation)` uses the same default local-commit/submission service. `preview-local-changes --scope Assets/MyGame` stays read-only. These direct APIs create no new God operation ID; inspect_queue remains the registered read-only operation.

Before committing, a private index builds a reviewed saved-source snapshot. The local journal streams each original file to disk and records its SHA-256 from the same bytes. File-sized reads are unnecessary even for a large unrelated asset. File discovery disables rename collapsing so staged moves include both old/new paths and their metadata. Native `git add` and `git commit --only` commit the selected paths while retaining unrelated index entries. Source, branch and unrelated-staging drift or a hook changing the reviewed tree stops submission; retain the actual commit/files and inspect the journal under `.git/gameforge_queue/local_commits`. A failed native commit may leave selected work staged. Nothing is reset or discarded to hide the failure. Existing merges/rebases, dirty detached HEADs and foreign index locks remain actionable.

If commit succeeds but queue access fails, the local commit remains. An unchanged retry reuses HEAD and the deterministic request ID without creating an empty or duplicate commit. Already committed history remains included; a scope cannot isolate earlier unrelated commits or separate tasks within one file.

After verifying a new remote request, GitFlow can prompt an idle publisher that shares the submission's local Git directory and configured remote. The publisher performs its normal remote poll, ownership checks and validation. Submissions from separate clones, unavailable local notifications and older clients use normal polling. Ownership recovery and remote access backoff keep their existing cadence.

Each background poll resolves the common Git directory and effective hook directory together under the processor lock. GitFlow freshly verifies every installed runner module and the guard before observing remote refs. When the service runs from the installed copy, the same file hashes verify both the deployment and executing runner. Calls from a separate source checkout still verify both copies.

For explicit snapshot-only use, `queue-local-changes --snapshot-only --scope Assets/MyGame` and `queue_local_changes(..., snapshot_only=True)` retain the previous detached checkpoint behavior, preserving live HEAD/index. The low-level `GitFlowCapture.capture` remains that explicit snapshot primitive. Normal `queue_local_changes` uses `commit_local` and advances the current branch.

## Publisher defaults and complete queue display

Use the UI's Auto-fill fields and start processor button for combined confirmed setup/start, and Refresh Queue Panel for all modern pages. Live queue updates is default-off, view-owned and read-only. The shared host's `ExecuteQueueAsync(preferences, new[] { "publisher-settings", "--unity", installedUnity }, cancellation: token)` reads defaults or validates/reuses the existing policy. It performs no setup or launch. New defaults require native zero-warning compilation. Enter the Edit Mode filter selected for the project when functional coverage is required. A supplied filter becomes a required final gate. Existing policies retain all configured checks.

`ConfigureGuardedUnityAsync` configures the new publisher, returns its `configuration_identity`, and installs local main protection before the Editor can launch it. Existing defaults return the same identity and report whether the configuration requires the guard. Use `InstallPushGuardAsync` to complete an interrupted installation while stopped. For an existing stopped owner, execute `resume-service --operator --expected-configuration <digest>` before `StartPublisher(preferences, expectedConfiguration)`. The service checks the configuration and any required guard under the owner lock. Startup dispatch is not readiness; inspect afterward. Modern `inspect --offset <n> --limit 64` pages expose `coverage.queue_identity`; collect all pages only while that identity agrees, otherwise report partial and refresh again. UI and API use these same commands and guards.

### Agent setup for a new Unity project

Begin in the intended Unity project root. If Forge is absent, use the [published BigBang first-install guide](https://github.com/Geurtsy/GeurtsGameForgeBigBang/blob/main/Documentation~/GettingStarted.md#install-bigbang) for the host preview and reviewed Compatibility and BigBang install. Use the [Forge setup owner](https://github.com/Geurtsy/GeurtsGameForge_Commandments/blob/main/GeurtsTechniques/GeurtsForgeSetupTechnique.md#separate-readiness-and-ownership) for approved vendor imports, Git source selection, God and Commandments. The host preview reports a fixed foundation pair. Read the selected God's minimum Compatibility version and use the catalogue's compatible published pin if an upgrade is required. Resolve licensed prerequisites locally through their owners.

After the separately confirmed Commandments installation, read its `AGENTS.md` and use its catalogue's released GitFlow pin. Verify Unity resolved GitFlow before using its publisher runner, and obtain approval for publisher startup in the selected project.

Verify the selected Git remote and its initial main. The initial commit must contain `ProjectSettings/GeurtsGameForgeQueueVersion.txt` with the reviewed three-part bundle version. The Unity **Create initial project version record** operator action uses the current PlayerSettings bundle version. Include that record and the project setup in the reviewed initial publication. On Windows, use matching Git checkout line endings for native session files in the publisher. Commit exact LF attributes for LF-generated Unity settings and package files before seeding main. Existing or legacy queues use their configured owner and recovery workflow.

Locate the exact GitFlow package Unity resolved and use the installed Python interpreter. Keep the consumer on main. Create a separate short, clean Git worktree for publisher control from the verified initial main. Use a dedicated local branch in that worktree. It shares the consumer's Git directory and remote.

In this example, `$project` is the main Unity checkout, `$control` is the new publisher control path, `$initialMain` is the reviewed remote main commit, `$runner` is `Tools~/Queue/GitFlowQueue.py` from the resolved package, and `$python` is the full path to `python.exe`.

```powershell
git -C $project worktree add -b gitflow-control $control $initialMain
if ($LASTEXITCODE -ne 0) { throw 'Publisher control worktree could not be created.' }

$settingsJson = & $python $runner --repository $control --remote origin publisher-settings
if ($LASTEXITCODE -ne 0) { throw 'Publisher settings could not be inspected.' }
$settings = $settingsJson | ConvertFrom-Json
if ($settings.state -ne 'new_publisher') { throw 'Use the existing owner workflow.' }

# Review $settings.workspace_root and $settings.unity before configuring.
$configJson = & $python $runner --repository $control --remote origin configure-unity --operator --require-push-guard --workspace-root $settings.workspace_root --unity $settings.unity
if ($LASTEXITCODE -ne 0) { throw 'Publisher setup did not complete.' }
$configurationIdentity = ($configJson | ConvertFrom-Json).configuration_identity
$guardJson = & $python $runner --repository $control --remote origin install-push-guard --operator --expected-configuration $configurationIdentity
if ($LASTEXITCODE -ne 0) { throw 'Complete local push protection before starting the publisher.' }
$guardJson | ConvertFrom-Json

# Complete any required publisher dependency preparation before dispatching this task.
$taskJson = & $python $runner --repository $control --remote origin install-windows-publisher-task --operator --expected-configuration $configurationIdentity --sync-checkout $project --start
if ($LASTEXITCODE -ne 0) { throw 'The Windows publisher task could not be verified.' }
$task = $taskJson | ConvertFrom-Json
$task
& $python $runner --repository $control --remote origin inspect
```

The processor root must be a new path of at most 39 characters. A long or occupied root returns `publisher_workspace_too_long` or `publisher_workspace_occupied`. Review the returned diagnostic's `workspace_root` when it offers an available alternative. If that field is absent, choose another unused short path. Setup leaves the selected directory and ownership records untouched when it rejects the path.

With a manually located Editor, supply the project's exact executable to `publisher-settings --unity` before setup. Review the proposed workspace or choose a short, unused root. The `configure-unity` command reserves it using the Editor's native zero-warning compilation policy. Supply `--test-filter` when the project requires functional coverage. Every selected test must pass without skips. When the project authorizes automatic repair, add `--enable-repair --codex-executable <path> --model <model-id> --effort <effort>` to the reviewed configuration command.

#### Prepare dependencies in the publisher worktree

The publisher compiles from `<workspace-root>/Workspace`. A new checkout contains the committed project. Prepare any licensed vendor imports and other ignored local prerequisites through their owners before dispatching the first request. If every prerequisite resolves from the published manifest, GitFlow can create its workspace on first use.

In a fresh reservation, create the detached worktree at the verified initial main before preparing its ignored dependencies.

```powershell
$publisher = Join-Path $settings.workspace_root 'Workspace'
git -C $control worktree add --detach $publisher $initialMain
if ($LASTEXITCODE -ne 0) { throw 'Publisher workspace could not be prepared.' }
```

After preparation, verify the publisher worktree is still detached at the reviewed commit in the same Git repository and `git -C $publisher status --porcelain --untracked-files=all` is empty. Keep licensed and prepared dependency sources out of Git. An existing workspace uses its configured owner and recovery flow.

If Compatibility prepared local Unity package sources for a portable project manifest, select the [reviewed owner-local package profile](#prepared-unity-packages-outside-git) before dispatch. Use the returned `configuration_identity` for Windows task registration.

#### Windows task lifecycle

The task starts at sign-in for the registering Windows user and runs with that user's ordinary privileges. It uses the immutable publisher runner, verified configuration and required local push guard. Keep the host powered on and the publisher account signed in. Set up Git authentication for noninteractive use. The task has no execution limit, suppresses overlapping launches and restarts up to three times after a process failure. A recorded graceful stop and requests requiring explicit continuation remain in effect.

Omit `--start` to register for the next periodic trigger or logon. The registration reports the exact task name and private log path. An identical registration is reused. If the task already exists with different settings, select the intended task in Task Scheduler and review its action before replacing it. For a runner change, request a graceful stop, wait for the task and owned process to exit and the shared lease to be released, then use the stopped-owner upgrade workflow. Remove the exact old registration after confirming its action and register the new runner and configuration identity. To restart an unchanged task after an intentional stop, use `resume-service` with the reviewed identity before dispatch.

If the host already has an approved supervisor, use `serve --operator --expected-configuration` with the reviewed identity and `--sync-checkout` with the separate local main checkout. After dispatch, run `inspect` and verify `recorded_processor.process_health` is `running`. An idle publisher is ready when the queue is empty. Check the recorded queue state and coverage separately. Use [the scoped submission workflow](QueueLocalChanges.md) from the task worktree, then verify both the integrated receipt and local checkout sync.

### Protect main in the local repository

Complete the initial version seed and publisher configuration first. While its local worker is stopped, select **Install or verify local push guard** or run `install-push-guard --operator --expected-configuration <identity>` using the identity returned by setup or publisher settings. The command targets the effective repository-owned hooks directory and records the installation in the common Git directory. Repeat it to verify the installed files. `--require-push-guard` records the requirement at configuration time. A configured publisher with that requirement checks the journal and hook before starting, resuming, or publishing to main. If setup was interrupted before installation, finish it against the existing configuration identity.

The guard requires the corresponding GitFlow receipt and lease successor when a push updates `refs/heads/main`. It chains the existing pre-push hook using its original bytes and arguments. With the recognized default Git LFS hook, a direct metadata-only lease successor skips the LFS call when cached attributes leave its JSON unfiltered. Local protection complements the server's ordinary branch permissions.

### Keep a separate local main worktree current

Pass `--sync-checkout <absolute-project-root>` to the supervised `serve --operator --expected-configuration <identity>` command. Use a separate linked worktree as the controller, with the local game worktree on main. The target must belong to the same Git repository and lie outside the owned publisher workspace. Set this option only when the user authorized local synchronization.

GitFlow checks the target at service startup, after successful publication and while idle. During an idle poll, a single advertisement of queue refs and remote main can confirm an already-current local checkout. A checkout that needs an update receives a fresh main and receipt check. Each local checkout check reads its exact root, common Git directory, branch, commit and worktree Git directory together. GitFlow compares the common directory with the repository locked for synchronization, checks for active Git operations, and repeats the checkout identity check before and after the fast-forward. A fast-forward requires the exact remote main and an integrated request with verified receipt, artifact hashes and source ancestry. When following a new delivery, GitFlow reads remote main and the recent request ref together. If the delivery matches remote main, it checks both exact commit objects together and fetches any missing objects in one batch without writing FETCH_HEAD. If a separate checkout is behind after an idle poll or main has advanced beyond the recent delivery, GitFlow requests remote main and the queue receipt refs together in a fresh advertisement. It verifies the exact integrated receipt for that advertised tip and fetches the missing main and receipt objects in one batch. It preserves staged, unstaged, deleted and untracked entries and blocks on overlapping work. The initial fast-forward status check can refresh Git's cached file metadata so an incoming file restored to the exact indexed bytes can fast-forward. An overlap may be resolved automatically for an exact stale generated bundle version or disjoint Unity dependencies. For the generated version, the verified incoming release changes only the publisher-owned bundle version in ProjectSettings.asset, and the only local settings difference is the version recorded by the prior local release. GitFlow journals and restores that generated value before the guarded fast-forward. Staged package or settings edits, ambiguous dependency changes, and other authored overlaps require review.

For the tracked Unity manifest and lock pair, GitFlow compares changed dependency names across both files and preserves unrelated local JSON. A simultaneous edit to the same dependency name requires review. Checked-out package files are replaced atomically, and reconciled local bytes stay outside Git objects. The local receipt lists the reconciled paths. GitFlow retains the private recovery journal if it cannot prove the expected checkout after an interruption. Inspect the journal and Git lock ownership before reviewing a failed synchronization. Each preservation scan uses the no-follow path check to classify regular files and records their exact byte hashes and index entries. It captures ordinary index modes and object identities from Git's porcelain status, and checks the index directly when status omits the entry, such as intent-to-add. For 128 or more changed paths, up to four workers collect the complete byte hashes before the comparison. Git refuses to overwrite ignored paths. A local conflict leaves the publisher available for other requests.

If release of the lease fails after an integrated receipt is verified, the publisher attempts the same guarded local fast-forward for that delivery. It records the request and candidate in the stopped publisher diagnostic and stops shared writes for ownership reconciliation.

On Windows, GitFlow checks whether any incoming path is open without delete sharing before writing the preservation journal or fast-forwarding. It records the blocking path and retries through the normal idle loop. The preservation journal still protects the checkout if a conflicting handle appears after the check.

To try one guarded fast-forward without starting a publisher, use `sync-checkout --operator --expected-configuration <identity> --worktree <absolute-project-root>`. Run it with the configured controller as `--repository`. Read `gameforge_queue/checkout_sync.json` in the common Git directory for the local outcome. The shared integration receipt and its gates stay governed by the normal publisher workflow.

Before the fast-forward, GitFlow records the expected local worktree and index in `gameforge_queue/checkout_sync_pending.json`. On restart or after an interruption, it rechecks the exact main commit and preservation snapshot. A match completes verification. If an edit changed or restoration cannot be proven, the pending record stays active and holds further local fast-forwards while the shared publisher remains available.

For a blocked local sync, read the local outcome and its `preservation_journal`. Compare the recorded worktree hashes and index entries with the current files, and review Git status, including ignored files when applicable. If the recorded work is restored exactly, the next sync can recheck it automatically. Once an operator has reviewed or reconciled the differences, run the same `sync-checkout` command with `--acknowledge-preservation <review_identity>` from the local outcome. It archives that exact journal and records the review without changing the checkout. A subsequent sync can then process the next verified delivery. Older retained post-fast-forward failures without a snapshot require that explicit review.

## Publisher, ownership and recovery

An operator configures one new short root. Ownership markers bind the repository, remote, runner hash and validation policy. Configuration and explicit stopped-owner adoption copy the complete GitFlow Python module family into a new immutable `<workspace>/Runner/<identity>/` directory and relocate only the owning GitFlowUnity.py policy arguments there. The manifest and owner record bind the complete copy. Long-lived `process` and `serve` CLI entry points forward into that reviewed copy in the same PID before acquiring ownership; repair/native helpers remain available if Unity removes the original package-cache folder. Use the CLI or configured runner for production processing; direct Python imports from an ephemeral package cache do not provide this startup boundary. Failed/tampered copies are preserved and refused, never overwritten or silently rebuilt. Old copies are retained; no automatic cleanup is introduced. One detached Git worktree shares the repository's object database; its Unity Library is reused. Failed/dirty candidates are preserved. There is no skip, bypass or advisory gate.

The publisher normally processes the oldest request. To run one explicitly prioritized waiting request, use `request-stop --operator` and verify the live owner and its children exited. Review the current remote control commit and publisher configuration, then run `process --operator --prefer-control <control-commit> --expected-configuration <digest>` with the configured runner. The processor refuses an active local service, stale selection, or unrelated request that has started or needs recovery. Remote ownership and the exact selection are verified before preparing a candidate. If the selected request needs continuation, keep the stop marker, verify its latest exact control commit and retained candidate, and add `--expected-request <same-control-commit> --expected-candidate <reviewed-candidate>`. After completion, use the supported resume procedure to continue oldest-first.

The publisher verifies dependencies, combines source with main, assigns one semantic version, and calls the native version adapter through PlayerSettings.bundleVersion. Protocol-1 version proof is explicitly requested and required. Legacy helper invocations without that flag retain their older behavior. Project-specific native derived identities require their own project adapter and required gate; this generic helper does not claim to implement them.

Every applicable configured check is required. Outside the proven documentation-only route above, compilation and final gates always run against the exact candidate. The native compilation gate uses CompilationPipeline.RequestScriptCompilation with CleanBuildCache and collects every assembly diagnostic; a warm Library cannot hide cached warnings. This rebuilds scripts while retaining imported-asset caches. See [Unity's supported full-compilation API](https://docs.unity.com/en-us/engine/6000.0/script-reference/unityeditor/compilation/compilationpipeline/requestscriptcompilation). Specialist evidence can be reused only for identical declared source objects, policy, command, environment and tool bytes, with unchanged retained artifact hashes. The publisher opens its local evidence cache on the first applicable specialist check and writes it only after a new specialist result. Mandatory checks keep their exact-candidate invocation and portable receipt. Use inputs ["."] when complete dependencies are uncertain. Zero errors, warnings and skips are required. A final check requires a report identifying the current invocation and candidate, and must leave the source clean and unchanged. After assigning a new version, the publisher records the exact HEAD from the clean-tree and merge-marker verification. It reads a separate pre-version HEAD only when the documentation exception is enabled. After each executed required gate and before publication, it verifies the exact candidate again. A moved candidate or an unfinished merge remains available for review. Moving main stops the candidate for explicit reviewed continuation instead of causing an automatic revalidation loop.

Required checks finish before an atomic update of main, request state and the shared lease. Each processor pass reads its configuration under the processor lock and uses the resolved common Git directory for the installed guard and status writes. The publisher resolves the controller Git directory again before publishing a new main and fences the lease if that directory changes. GitFlow uses exact source identities directly and resolves symbolic references before dispatch. A separate checkout is checked against the owner’s object store once per atomic update. Independent stores transfer each exact object under its existing lease and transport allowance. Each successful push is verified with one authenticated ref advertisement for the exact lease child and all targets it published. A missing or changed target fences the owner and retains the observed refs for reconciliation. Portable receipts and raw gate artifacts live in the request commit, outside game source. When several new blobs are written, GitFlow passes their exact bytes to Git together through temporary files in the common Git directory. Git stores the bytes without filters. The direct stdin route remains available if scratch storage is unavailable. Later states preserve them. Published recovery verifies the complete portable receipt and artifact hashes and the main and source ancestry before synchronizing checkouts. GitFlow checks expected blob identities and lengths together for the receipt and all gate artifacts before reading them in groups of at most 16 blobs and 8 MiB. It compares the portable receipt with the request before accepting any gate evidence. An individual larger blob is read on its own. Every artifact is checked against its recorded digest, and documentation-only scope is reconstructed from the proven candidate. Recovery reuses the original version and required-check results. After reading remote main afresh, the publisher verifies that it contains both recorded commits with one Git ancestry query before updating its checkouts. A clean checkout whose HEAD and remote-tracking main both match the freshly verified remote main already satisfies synchronization. Dirty original checkouts remain untouched and leave the request Published until explicitly reconciled. A non-main task branch is not silently moved.

Queue refs use refs/heads/gameforge/queue and the shared lease uses refs/heads/gameforge/integration-lease. Lease protocol 1 follows the [current ownership timing](#shorter-ownership-timing-and-adoption). Older supported records retain their declared interval. A contender observes an unchanged exact object for the full monotonic interval. PID and wall-clock timestamps never grant ownership. A publisher claiming work reads the lease and exact remote main together. The verified claim retains that main as the candidate base, and the publisher reads main again after required validation before delivery. All publication targets are atomically fenced. Ambiguous writes fence the owner and preserve verification evidence. Owner inspection exposes machine, owner, request/stage and recorded renewal separately from unknown process health.

Before merging a request, the publisher verifies its reserved workspace and checks for dirty files and an incomplete merge. It matches the workspace to the locked common Git directory and reads clean status and exact HEAD together before reusing a workspace at verified main. An older workspace still requires a fast-forward, and divergent work remains available for explicit recovery.

Each publisher poll reads a fresh request-ref advertisement. The running publisher reuses the integrated status of an exact control commit observed in that process. New and changed refs are read and checked before selection. A process restart begins with no saved polling state.

Start configured background publisher starts one deterministic native program. It is not proof of readiness; inspect the shared owner and local recorded state. Graceful stop finishes the owned request before exiting. Prepare stopped publisher to resume only removes a known stop marker under OS ownership locks. Blocked requests require exact same-request continuation with reviewed request/candidate commits. Unchanged failed inputs are not retried.

After a manual Forge update, Adopt this installed runner after stopping requires stopped local owners, a released shared owner and the exact reviewed configuration identity. It preserves requests, candidates, repair history and evidence, journals both configurations and updates only the configured runner/owned adapter paths. An interrupted ownership/configuration mismatch fails closed for operator reconciliation. This action installs nothing and does not restart the processor.

### Prepared Unity packages outside Git

Use this opt-in publisher policy when Compatibility has already prepared Unity dependencies locally. Keep the packages, preparation records and profile outside Git checkouts. The profile uses `schema: 1`, the exact `compatibility_revision` Git commit and a `packages` object. Each key is a Unity package ID. Its value declares an absolute `path`, the candidate lock's `original_version` and the local package's `prepared_version`. Prepare and validate those sources through Compatibility first.

With the publisher stopped and the shared lease released, run the adopted `GitFlowQueue.py` with `--repository <controller> set-local-unity-packages --operator --expected-configuration <identity> --profile <absolute-json-path> --profile-sha256 <reviewed-sha256>`. Use `--clear` in place of the profile and hash to remove the policy. Keep the exact existing native commands and compilation requirements. When adopting a different Compatibility release or Unity package version, review and select a matching profile before resuming.

Before claiming a request that requires native versioning or mandatory compilation, GitFlow checks the configured profile hash and prepared package identities. An unavailable or changed profile leaves the original request queued and records `waiting_for_local_unity_packages` with the cause. Restore the exact reviewed inputs and the background publisher will check again on its normal polling interval. Already published requests can finish synchronization using their existing receipts.

The publisher verifies the candidate pin and package identities, then selects the prepared files for native versioning and the full compilation gate. It checks Unity's actual package resolution and observes local paths, sizes and modification times before and after validation. It reuses file enumeration metadata within each scan and checks directories again before opening them. On Windows, an empty Unity directory-monitor file matching the engine name at a package root is excluded from the comparison. Nested files, nonempty files and reparse points remain subject to the package inventory checks. The parent restores the tracked manifest and lock bytes after the child stops and checks that the candidate is clean before publishing. Receipts record package identities, versions and the profile identity. Other leaf commands and the portable game manifest keep their normal dependencies.

Final receipt publication inherits the evidence blobs from the verified published record. GitFlow still verifies the remote request before recording synchronization and rechecks portable evidence when resuming.

Publisher ref reads batch missing exact Git objects, check control headers in one pass and retain small request payload groups. Sensitive ref and lease checks read the remote freshly. The lease commit is read locally by its exact advertised identity, using Git without replace objects. An unavailable local object is fetched by that exact identity and checked before its metadata is used. After a ref-query timeout, the one verification retry may use up to 45 seconds for that ref query within a shared 90-second read allowance. Apply the [publisher ownership timing](#shorter-ownership-timing-and-adoption) to heartbeat scheduling and write bounds. A timed-out write fences the owner for exact stopped-owner reconciliation. See [reference-read behavior and limits](QueueConsole.md#bounds-and-truthful-evidence). The source-only benchmark is `python Tools~/Queue/BenchmarkGitFlowReferences.py --output <new-task-owned-report.json>` from a Git source checkout retaining commit 2e5ab9a. It creates only disposable local repositories and requires an existing output directory; results are synthetic local evidence, not production or LFS savings forecasts.

## Native compiler prerequisite and evidence

Use the published Compatibility owner for exact dependency preparation and coherent native reference settings. God 0.44.4 requires that independent core; it is not an optional peer brick. The minimum fixture used Compatibility 0.1.1; the selected Unity 6000.6.8f1 fixture uses released Compatibility 0.2.0 and its reviewed profile. Preserve licensed originals and use the owning preparation/adoption workflow. Never patch PackageCache or suppress warnings.

`GitFlowUnity.py compile-project` requires its evidence directory outside the Unity project. It performs a native full script rebuild and scans the complete log, then invokes the installed Compatibility qualifier over every actual source-bearing compiler response with compiler/analyzer default diagnostics. With stable Compatibility 0.5.0 or later and at least 16 available logical CPUs, it requests twelve workers and verifies the reported count against the number of responses. Otherwise the installed qualifier selects the count. Private response copies restore default diagnostics while preserving the compiler inputs. The shared deadline includes both stages.

A reviewed Windows publisher running GitFlow 0.21.0 with the matching Unity GitFlow package can opt into single-launch validation. Use configure-unity with --joined-native-validation for a new publisher, or run set-joined-native-validation --operator --expected-configuration <reviewed-identity> --mode enabled after stopping an existing publisher between requests. Refresh the scheduled task's reviewed configuration identity using the ordinary registration and startup procedure. Use --mode disabled to return to separate native invocations. Leave this option off with older Unity GitFlow packages.

From GitFlow 0.21.2, single-launch validation also supports the standard Git LFS post-commit and post-merge wrappers. GitFlow stages the proposed version in a private index and lets Unity compile the exact candidate. After the Unity session restores its local files, GitFlow commits the same version through Git so the standard post-commit hook runs. The resulting commit must match the validated candidate before publishing. Custom version hooks and commit signing use separate launches.

The first required check must be the standard Unity compilation command for the same Editor and project as versioning. Documentation-only applicability, native metadata recovery and custom commit or merge hooks keep the separate invocation path. The controller captures the version and temporary package file originals before launch, verifies the saved version, prepares an exact version-only commit in a private index and records its identity before allowing Unity to start compilation. Full native rebuild, independent compiler qualification and every remaining check still apply. The required gate receipt identifies the exact stamped commit. On a proven interruption, a replacement owner restores the captured originals and reruns the mandatory checks under fresh ownership. A prepared stamped commit is retained when its exact version-only transition verifies.

The gate emits flat portable `result.json` and `compiler-qualification.json` with run/candidate identities and hashes. Full input inventories, copied responses and derived assemblies remain in a private sibling `<evidence>.compiler-private` directory; its launcher log is private too. Retain those owner-local records and publish only safe summaries. Any diagnostics, ignored immutable code assets, incomplete inputs or changed native/private-policy inputs fail the gate. No success receipt is written after failure.

## Project repair and remaining safeguards

On a Git merge conflict in one Unity scene, the publisher first checks whether the submitted scene differs only by a single missing typed asset reference and already-shared additions. The configured publisher launches the existing licensed Editor in its isolated publishing workspace, saves and reopens the scene, checks that Unity wrote just the expected reference, and attaches source-bound proof to the request. This runs before model repair and still requires the existing compiler and runtime checks. Competing edits, incomplete proof, unexpected writes or a licensing failure preserve the conflict and give a native recovery diagnosis; the queue never applies a text patch to make such a scene merge pass.

Automatic repair remains separately authorized and disabled by default. Existing enabled processors require explicit stopped-owner runner adoption; publication never installs or starts a consumer. The obsolete conflict_paths field/command remains compatible configuration data, but no longer limits the project-workspace resolver.

Authorized repair can inspect and fix any relevant project file, including files outside the submitted diff, Editor scripts, shaders, packages/vendor source, tests, settings, assets and metadata. It supports creation, deletion, rename, binary changes and whole-file replacement with no fixed file/edit-count ceilings. Preserve licences, notices, asset GUIDs and existing features. Use the source/owning generator for generated outputs, and supported Unity APIs for Unity-owned serialization.

Only five safeguards remain: preserve the active checkout and originals; keep changes relevant and exclude credentials/unrelated projects; keep independent validation and publication controllers protected; retain one fenced queue publisher; and retain the original three-hour total budget. All independent gates, warning/error/skip requirements and repository protections remain in force. Necessary independent-gate corrections need a separate reviewed change.

The controller copies complete saved nonignored candidate content into a short owner-local Repair/<identity>/Original and Proposed tree without Git metadata, remotes or ignored Unity caches. Codex edits only Proposed through workspace-write file/shell tools and official-documentation search. A separate read-only model pass checks the complete changed-file manifest and actual before/after artifacts for relevance, feature preservation and unchanged validation coverage. Rejected artifacts never change the candidate. The controller verifies original HEAD/index/membership/raw hashes and reviewed artifact hashes before importing the exact reviewed bytes, rerunning the staged whitespace guard, committing, and rerunning independent checks. All artifacts, responses and hashes are retained. Before independent review, a private Git index copied from the real candidate stages the proposed changes and runs the same authored-text whitespace guard, including previously staged source outside the proposal. A rejected check records preflight.json and returns its diagnostics to the next proposal within the original budget only after proving the real HEAD/index/status stayed unchanged. Native .overlay serialization joins the existing .asset/.meta/.prefab/.unity exception; exact reviewed payload bytes are preserved. Other Git, ownership, concurrent-change, import or commit failures remain actionable blockers, never blind retries of uncertain writes.

Independent file validation, two-copy capture, hashing and candidate-byte audits use up to eight I/O workers. Every original path/reparse, membership, index, raw-byte, protected-file and review check remains; imports and Git publication stay serialized. The local state names snapshot, proposal, proposal audit, formatting check, review, review audit and application; each completed attempt retains phase seconds. These are measured stages, not inferred completion percentages.

Model repair starts at the exact diagnostic and affected symbols; review inspects every changed artifact and directly affected dependencies without repeating the controller's complete tree hash scan. Neither model phase runs final queue gates. Unchanged failed native licensing/IPC/access calls are not retried inside the sandbox; report the exact unavailable native action promptly, never hand-edit Unity serialization. The original selected model/effort, full project availability, overall deadline and independent review/gates remain unchanged. A faster file benchmark does not guarantee a fixed total repair duration.

No application-imposed byte limits apply to repair files, diagnostics/logs, model input/output, queue control records or portable gate evidence. The controller passes file paths rather than embedding project contents; the model reads/searches complete on-disk files in useful portions within its actual context window. Resource exhaustion, unavailable tooling and filesystem/platform limitations remain real failures, not a promise of infinite capacity. Viewer pagination/redaction/display limits are separate and unchanged.

The original three-hour start and all attempts survive restart, adoption and model changes. There is no three-no-progress-attempt cutoff and no ten-minute model-call ceiling; each call receives only the remaining overall budget. Previous failures/review reasons are supplied to later attempts. A reply or review after the deadline cannot be applied. Explicit unavailable access/project decisions, uncertain interrupted application, ownership loss and failed independent gates remain blockers. Known model/review failures preserve the unchanged candidate and isolated artifacts for a reviewed continuation.

Configured model/effort remains primary. On Windows, select the installed Microsoft Store Codex executable and explicitly choose `--follow-codex-desktop` with `configure-unity` or the stopped-owner `set-repair-model` command. If an app update removes that path, GitFlow resolves one current registration of the same Codex package family and architecture from the same WindowsApps root and rechecks the selected model and effort. Use `set-repair-model --pin-codex-executable` to keep the exact selected executable path, or supply a new exact executable without the follow option. Missing or ambiguous registrations keep the request recoverable and stop before inference. The original repair deadline includes executable discovery. An optional repair.fallbacks array of {model, effort} objects permits an ordered alternative when the primary selection is absent from the signed-in local catalogue; actual selection is recorded. No unconfigured model is silently selected. Local Codex owns sign-in. Environment API keys are not passed; apps/plugins/hooks, subagents, memories and desktop/image tools are disabled to keep work inside the project and preserve the no-visual/background boundary. No approval dialogs or desktop input are requested.

Find Python and Codex executables and DiscoverModelsAsync retain their local discovery behavior. DiagnoseAsync remains a separately authorized read-only proposal API; discovery alone does not prove inference access. Repair/source acceptance uses controlled transports, not a claim that live paid inference or a game has passed.

## Storage and measurement

Storage measurement is read-only, bounded and reports unique logical file bytes and incomplete paths. It does not report physical allocated clusters or delete anything. The fixed three-request benchmark retains one source/cache per full-clone baseline request and compares that with one shared workspace/cache plus all evidence. See Evidence/0.2.0/StorageBenchmark.json for actual samples and limits. Production Dreadvault measurements are separate read-only snapshots, not claimed savings.

All failed candidates and evidence are retained. Portable gate evidence has no application-imposed byte ceiling. There is no automatic cleanup, compression or deletion of user workspaces, old Library directories, recovery archives or queue history. Long-term archive policy and low-disk operational thresholds need an explicit owning project decision.

## Manual Forge updates only

GitFlow never installs or updates itself, another Forge package or managed Commandments on startup, refresh, module enable, model selection or queue activity. Actual package/documentation updates belong to the user's current explicit Update action and owning confirmation. Processing user-submitted game changes is the separate, explicitly authorized queue workflow. God manual-update-policy changes are owned by another task; this candidate uses existing shared settings/theme APIs and does not edit that worktree.

## Legacy read-only API example

The legacy inspector retains its 45-second / 128-request read bounds, dated snapshots, no automatic refresh, preserved checkout and temporary observation object store. Public HTTPS and absolute local remotes are its supported transports. It reads recorded legacy claims; it does not prove live integration or operate the legacy runner.

<!-- GEURTS-EXAMPLE: Tools~/Examples/InspectionExample.cs -->
```csharp
using System.Threading.Tasks;
using Geurts.GameForge.GitFlow.Editor;

namespace Geurts.GameForge.GitFlow.Examples
{
    /// <summary>Explicit code path for the same read-only refresh used by the Editor controls.</summary>
    public static class InspectionExample
    {
        /// <summary>Reads once through the active lifecycle owner; the returned snapshot retains unavailable evidence.</summary>
        /// <param name="existingRepository">Existing local Git checkout to observe.</param>
        /// <returns>The shared immutable snapshot, or null if the module is disabled.</returns>
        public static async Task<GitFlowSnapshot> InspectOnce(string existingRepository)
        {
            GitFlowInspection service = GitFlowBrick.Service;
            return service == null ? null : await service.RefreshAsync(new GitFlowTarget(existingRepository));
        }
    }
}
```

## Provenance and validation limits

GitFlowLease.py adapts the user-owned Dreadvault Tools/IntegrationQueue/lock_lease.py at commit 088c912769bb4de67443707a24558d6dee08e4f0, adding the reusable adapter, contained process transport and recorded owner work fields. Dreadvault's live processor, policy, queue and Unity session are outside this package's implementation scope.

The release gate binds C#, Python and assembly definitions. Validation.md names actual acceptance and remaining publication blockers. Headless tree construction is not a rendered interactive UI acceptance; model metadata is not paid inference; local bare remotes are not actual GitHub contention evidence. Never substitute historical 0.1.2 reports for this candidate.

<!-- GEURTS-RELEASE-CONTEXT:BEGIN -->
```json
{
  "packageId": "com.geurts.gameforge.gitflow",
  "packageVersion": "0.21.3",
  "dependencies": {
    "com.geurts.gameforge.god": "0.44.4",
    "com.unity.nuget.newtonsoft-json": "3.2.2"
  }
}
```
<!-- GEURTS-RELEASE-CONTEXT:END -->
