# Queue your Unity changes

Make a change, save it, click Queue local changes, and check the confirmation. The queue is a waiting list. A background program checks and combines the waiting changes before they join the shared accepted project.

Open this guide any time with Help - Queue local changes in the GitFlow window, or Tools > Geurts Game Forge > GitFlow Help. It stays inside Unity.

TRY A SMALL CHANGE
1. Change an enemy prefab's Movement Speed from 3 to 4 in the Inspector. Save the prefab and your scene.
2. Open Tools > Geurts Game Forge > GitFlow. Expand Queue saved local changes. An optional title such as Increase enemy movement speed makes the change easier to recognize.
3. Click Queue local changes. If Unity asks you to save a scene, save it. Give an untitled scene a filename first. Cancelling stops this action and keeps your work.
4. Look for Queued. This confirms that a recorded checkpoint of your saved changes is on the waiting list. You do not need a separate Git client, terminal, manual commit or branch push for this action.
5. Click Inspect reusable queue once when you want an update. Wait for the background checks and delivery; you do not need to repeat the same tests yourself.

UNDERSTAND THE RESULT
Queued: received, waiting for checks. Queued does not mean delivered.
Preparing / Validating: the background program is combining or checking the changes.
Published: the checked changes have reached main, the shared accepted version. Required local synchronization is still pending.
Integrated: delivery and required local synchronization have completed.
Blocked / Validation failed: work stopped for a specific problem. Your work is retained. There is no skip button.

Waiting for local Unity packages: the request is queued while the publisher waits for its reviewed prepared package profile. The operator can restore the profile and the running publisher will check it again.

WHAT GETS INCLUDED?
Capture Scope is the project folder selected during setup. The button takes saved changes in that folder and the Unity metadata that identifies those assets. Preview saved changes shows the saved files it would include and any excluded files. It does not save unsaved work itself.

GitFlow checks shared asset and folder metadata together with literal paths. Existing tracked and non-ignored companions can be included. An ignored required companion stops the preview or capture so its Git rules can be reviewed.

Use a narrow task folder, such as Assets/MyGame/Enemies, if you are also working on something unrelated. The tool cannot distinguish two different tasks inside the same file. Cached, generated, licensed/vendor and validation/tool files are excluded, as are queue-owned version records and package manifests. Git's ignore rules still apply.

GitFlow now commits the included saved changes on your current branch before submitting them. Included changes stop appearing as uncommitted; unrelated staged and working edits remain. Configured Git hooks and signing still run. If queue access fails after the commit, it stays saved locally and an unchanged retry reuses it. Earlier committed branch history is also included, so use an appropriate task branch. Advanced callers can explicitly request snapshot-only behavior through the CLI/API.

FIRST-TIME SETUP
For a new Forge project, complete the normal BigBang and God setup, then install and enable GitFlow via God. In Queue host and local Codex, choose installed Python, the project's Git repository and its existing remote. Choose a first-party Capture Scope and save preferences. Ordinary queue use requires no model.
Use Create initial project version record in the active project's GitFlow window. Commit that file with the reviewed initial project source and publish the initial main using the repository's setup procedure. The processor preflight verifies that exact remote version record before offering new publisher setup. It does not create another Git repository, overwrite a version, or change hosting protections.

Your queue operator configures the background program once using Operator - Configure and start publisher. Use a new processor workspace path of at most 39 characters and the installed Unity Editor. If setup rejects that path, review the suggested available root in the diagnostic or choose another unused path. Model discovery is only needed for model features. The queue does not migrate an existing older queue automatically. A start request needs a subsequent status check before it is considered ready.

QUICK START AND QUEUE PANEL
In Operator - Configure and start publisher, click Auto-fill fields and start processor. Review the detected workspace, Unity executable and checks, then confirm. Every new publisher requires zero-warning compilation. If the project calls for Edit Mode tests, enter the relevant filter before starting setup. A supplied filter becomes a required gate. Existing publishers retain their policy. The initial queue version record must already be committed on main.

Refresh Queue Panel shows every modern queue item and its status. It says No active items in Queue when complete inspection finds none, and says when the local publisher is not started or not running. Enable Live queue updates for refreshes every 15 seconds while this view stays open, or refresh manually. A legacy or unreadable queue is reported explicitly and never displayed as empty.

THE BACKGROUND PROGRAM AND COMMON FIXES
The processor is the background program that checks, combines and publishes changes. Publication means those changes reach the shared accepted version. Inspect reusable queue once shows its recorded computer, owner, current work and latest recorded update. These are dated observations, not a guarantee that it is healthy. Unknown does not mean available. The advanced Details panel retains the complete results for your operator.

ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â¢ No eligible changes: save your scene/assets and check Capture Scope and the preview's excluded list.
ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â¢ Unsaved or untitled scene: save it first. Save unsaved Prefab Mode work before queueing. Play Mode, compilation and asset import must finish first. If a selected scene and unrelated assets both have unsaved edits, GitFlow stops so Unity cannot save that unrelated work through its scene-save flow.
ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â¢ Files changed during capture: finish editing or importing, review the preview, then try again. Nothing was discarded.
ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â¢ Uncertain confirmation: inspect the existing request first. The same unchanged snapshot reuses its original queue entry. Do not repeatedly submit it.
ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â¢ Failed checks: ask the operator to inspect the recorded failure and continue that same request after a correction. Later requests cannot jump over it.
ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â¢ Published but not Integrated: your original files may still contain local edits. GitFlow refuses to overwrite them. Ask the operator to reconcile those preserved edits and synchronize through supported Git tooling. Do not discard work merely to clear the message. Recovery does not assign another version or repeat completed checks.

Forge packages and documentation never update automatically through GitFlow. After you deliberately install an update and stop the publisher, the operator can explicitly adopt the already installed runner; that action installs nothing and retains existing work.

Automatic repair is disabled until the operator authorizes it. When enabled, it can repair relevant project files, including shaders, Editor scripts, packages and large files, in a separate workspace. It may create, delete, rename or replace files. An independent review checks proposed changes before application, and the queue still runs its required checks. There are no fixed repair size/edit-count limits or three-failure cutoff. The original three-hour budget and full history survive restarts. Your active project, credentials, unrelated work, independent checks and queue ownership remain protected.

OPTIONAL EXISTING-COMMIT ROUTE
If you already use a Git client, Submit committed work accepts a clean recorded checkpoint: save Unity, select only task-owned changes and necessary metadata, record a meaningful commit, then fill Title, Implementation summary and Version increment and click Submit exact source once. This is optional; basic Queue local changes creates its own checkpoint.

Submission reads the remote main, exact request, and legacy guard together before writing. GitFlow verifies the submitted ref in a separate read after the push and reconciles an uncertain push by exact source.

A verified new submission from the same local Git repository can wake an idle publisher. Submissions from another clone are picked up on the normal polling schedule.

An ordinary Git push does not add work to the queue automatically. Direct pushes to main bypass this queue review. Follow the repository's existing branch protection policy; GitFlow does not change hosting permissions or rules.

<!-- GEURTS-RELEASE-CONTEXT:BEGIN -->
```json
{
  "packageId": "com.geurts.gameforge.gitflow",
  "packageVersion": "0.20.19",
  "dependencies": {
    "com.geurts.gameforge.god": "0.44.4",
    "com.unity.nuget.newtonsoft-json": "3.2.2"
  }
}
```
<!-- GEURTS-RELEASE-CONTEXT:END -->
