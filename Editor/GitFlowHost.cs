// IMPORTANT: This script must comply with GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsTechnicalTechnique.md and folder placement rules in GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsFolderStructureTechnique.md.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Geurts.GameForge.God;
using Newtonsoft.Json.Linq;
using UnityEditor.PackageManager;

namespace Geurts.GameForge.GitFlow.Editor
{
    /// <summary>Shared Editor bridge to explicit deterministic host actions and local Codex metadata.</summary>
    public sealed class GitFlowHost : IDisposable
    {
        private readonly BrickSettingsStore _settings;
        private readonly CancellationTokenSource _stopping = new CancellationTokenSource();
        private readonly string _package;
        private int _busy;

        /// <summary>Retains the owner settings service and installed package path without launching anything.</summary>
        public GitFlowHost(BrickSettingsStore settings)
        {
            _settings = settings ?? throw new ArgumentNullException(nameof(settings));
            _package = PackageInfo.FindForAssembly(typeof(GitFlowHost).Assembly)?.resolvedPath
                ?? throw new InvalidOperationException("GitFlow must be resolved by Unity Package Manager.");
        }

        /// <summary>Reads only this package's supported non-secret settings; invalid data remains an error.</summary>
        public GitFlowPreferences Load() => _settings.Load<GitFlowPreferences>(GitFlowBrick.PackageId);

        /// <summary>Saves selected paths/model/effort without starting a model request or processor.</summary>
        public void Save(GitFlowPreferences preferences)
        {
            string error = preferences.ValidateSettings();
            if (!string.IsNullOrEmpty(error)) throw new InvalidDataException(error);
            _settings.Save(GitFlowBrick.PackageId, preferences);
        }

        /// <summary>Queries the installed Codex metadata interface; no inference or project context is sent.</summary>
        public Task<JObject> DiscoverModelsAsync(GitFlowPreferences preferences, CancellationToken cancellation = default)
        {
            if (preferences == null) throw new ArgumentNullException(nameof(preferences));
            GitFlowToolDiscovery.RequireSelected(preferences.PythonExecutable, "Python");
            GitFlowToolDiscovery.RequireSelected(preferences.CodexExecutable, "Codex");
            return RunAsync(preferences.PythonExecutable, "GitFlowModels.py", new[] { "--executable", preferences.CodexExecutable, "list-models" }, 45, cancellation);
        }

        /// <summary>Executes an explicit supported host command; callers retain the operation's authorization boundary.</summary>
        public Task<JObject> ExecuteQueueAsync(GitFlowPreferences preferences, IEnumerable<string> arguments, int timeoutSeconds = 60, CancellationToken cancellation = default)
        {
            ValidateTarget(preferences);
            return RunAsync(preferences.PythonExecutable, "GitFlowQueue.py", new[] { "--repository", preferences.Repository, "--remote", preferences.Remote }.Concat(arguments), timeoutSeconds, cancellation);
        }

        /// <summary>Refuses empty or missing explicit action targets instead of resolving them against the package working directory.</summary>
        private static void ValidateTarget(GitFlowPreferences preferences)
        {
            if (preferences == null || string.IsNullOrWhiteSpace(preferences.Repository) || !Path.IsPathRooted(preferences.Repository) || !Directory.Exists(preferences.Repository))
                throw new ArgumentException("Select an existing absolute repository path before a queue action.");
            if (!System.Text.RegularExpressions.Regex.IsMatch(preferences.Remote ?? "", "^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,63}$"))
                throw new ArgumentException("Select an existing remote name before a queue action.");
        }

        /// <summary>Runs one authorized proposal request without applying it; supplied context must be separately reviewed.</summary>
        public Task<JObject> DiagnoseAsync(GitFlowPreferences preferences, string contextPath, CancellationToken cancellation = default)
            => RunAsync(preferences.PythonExecutable, "GitFlowModels.py", new[] { "--executable", preferences.CodexExecutable, "diagnose", "--model", preferences.Model,
                "--effort", preferences.ReasoningEffort, "--context", contextPath, "--authorize-diagnosis" }, 650, cancellation);

        /// <summary>Configures a new exclusive Unity publisher with native zero-warning compilation and any project-selected tests.</summary>
        /// <param name="preferences">Selected repository, remote, and local tools.</param>
        /// <param name="workspace">New short workspace reserved for this publisher.</param>
        /// <param name="unity">Installed Unity executable for this project.</param>
        /// <param name="testFilter">Optional Edit Mode filter. A supplied filter becomes a required gate.</param>
        /// <param name="automaticRepair">Whether the operator authorized automatic source repair.</param>
        /// <param name="cancellation">Cancellation for the configuration client.</param>
        /// <returns>The configuration response, including its reviewed identity.</returns>
        public async Task<JObject> ConfigureUnityAsync(GitFlowPreferences preferences, string workspace, string unity, string testFilter, bool automaticRepair, CancellationToken cancellation = default)
        {
            if (!File.Exists(unity)) throw new ArgumentException("Select the installed Unity Editor.");
            string adapter = Path.Combine(_package, "Tools~", "Queue", "GitFlowUnity.py");
            var common = new[] { "--repository", "{repository}", "--unity", unity, "--evidence", "{evidence}" };
            var checks = CreateUnityChecks(preferences.PythonExecutable, adapter, common, testFilter);
            var versionCommand = new List<string> { preferences.PythonExecutable, adapter, "synchronize-version" };
            versionCommand.AddRange(common); versionCommand.AddRange(new[] { "--version", "{version}" });
            var policy = new JObject { ["schema"] = 1, ["version_file"] = "ProjectSettings/GeurtsGameForgeQueueVersion.txt", ["checks"] = checks,
                ["native_version_command"] = new JArray(versionCommand), ["native_version_outputs"] = new JArray("ProjectSettings/ProjectSettings.asset"),
                ["repair"] = new JObject { ["enabled"] = automaticRepair, ["window_seconds"] = 10800, ["executable"] = preferences.CodexExecutable,
                    ["model"] = preferences.Model, ["effort"] = preferences.ReasoningEffort } };
            string temporary = Path.Combine(Path.GetTempPath(), "gitflow_policy_" + Guid.NewGuid().ToString("N") + ".json");
            try
            {
                File.WriteAllText(temporary, policy.ToString(), new UTF8Encoding(false));
                return await ExecuteQueueAsync(preferences, new[] { "configure", "--operator", "--workspace-root", workspace, "--policy", temporary }, 60, cancellation);
            }
            finally { if (File.Exists(temporary)) File.Delete(temporary); }
        }

        /// <summary>Builds the required compilation check and adds a final test check when a filter was supplied.</summary>
        /// <param name="python">Selected Python executable.</param>
        /// <param name="adapter">Path to the owning native Unity adapter.</param>
        /// <param name="common">Repository, Editor, and evidence arguments shared by the checks.</param>
        /// <param name="testFilter">Optional project-selected Edit Mode test filter.</param>
        /// <returns>Required checks for the new publisher policy.</returns>
        internal static JArray CreateUnityChecks(string python, string adapter, string[] common, string testFilter)
        {
            var checks = new JArray();
            var actions = string.IsNullOrWhiteSpace(testFilter) ? new[] { "compile-project" } : new[] { "compile-project", "run-tests" };
            foreach (string action in actions)
            {
                bool compilation = action == "compile-project";
                var command = new List<string> { python, adapter, action };
                command.AddRange(common);
                command.AddRange(new[] { "--run", "{run}", "--candidate", "{candidate}" });
                if (!compilation) command.AddRange(new[] { "--test-filter", testFilter });
                checks.Add(new JObject
                {
                    ["name"] = compilation ? "compile_project" : "validate_project",
                    ["kind"] = compilation ? "compilation" : "final",
                    ["command"] = new JArray(command),
                    ["inputs"] = new JArray("."),
                    ["timeout_seconds"] = 7200
                });
            }
            return checks;
        }

        /// <summary>Returns the exact raw identity of an explicitly selected regular policy without executing it.</summary>
        public static string PolicyFingerprint(string policyPath)
        {
            string path = Path.GetFullPath(policyPath);
            if (path.Length >= 260 || !File.Exists(path) || new FileInfo(path).Length > GitFlowInspection.MaximumJsonBytes)
                throw new ArgumentException("Select an existing regular policy file no larger than one MiB at a short path.");
            for (string current = path; !string.IsNullOrEmpty(current); current = Path.GetDirectoryName(current))
                if ((File.Exists(current) || Directory.Exists(current)) && (File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0)
                    throw new ArgumentException("Select an ordinary policy path, not a link or reparse point.");
            using (var hash = SHA256.Create()) return BitConverter.ToString(hash.ComputeHash(File.ReadAllBytes(path))).Replace("-", "").ToLowerInvariant();
        }

        /// <summary>Configures a selected repository only from the exact reviewed policy; no publisher is started.</summary>
        public Task<JObject> ConfigurePolicyAsync(GitFlowPreferences preferences, string workspace, string policyPath, string expectedPolicyFingerprint, CancellationToken cancellation = default)
        {
            if (string.IsNullOrEmpty(expectedPolicyFingerprint) || PolicyFingerprint(policyPath) != expectedPolicyFingerprint)
                throw new InvalidOperationException("The reviewed policy changed. Select and review it again before configuring.");
            return ExecuteQueueAsync(preferences, new[] { "configure", "--operator", "--workspace-root", workspace, "--policy", policyPath,
                "--policy-sha256", expectedPolicyFingerprint }, 60, cancellation);
        }

        /// <summary>Starts an independent windowless Python host; the host's OS locks reject duplicate service ownership.</summary>
        public void StartPublisher(GitFlowPreferences preferences)
            => StartPublisher(preferences, null);

        /// <summary>Starts only the exact reviewed configuration; the background owner checks it under its existing service guard.</summary>
        public void StartPublisher(GitFlowPreferences preferences, string expectedConfiguration)
        {
            ValidateTarget(preferences);
            if (expectedConfiguration != null && !System.Text.RegularExpressions.Regex.IsMatch(expectedConfiguration, "^[0-9a-f]{64}$"))
                throw new ArgumentException("A reviewed publisher configuration requires its exact SHA-256 identity.");
            string tool = Path.Combine(_package, "Tools~", "Queue", "GitFlowQueue.py");
            if (!File.Exists(preferences.PythonExecutable) || !File.Exists(tool)) throw new FileNotFoundException("The selected Python executable or queue runner is missing.");
            var arguments = new List<string> { tool, "--repository", preferences.Repository, "serve", "--operator" };
            if (expectedConfiguration != null) arguments.AddRange(new[] { "--expected-configuration", expectedConfiguration });
            var start = new ProcessStartInfo(preferences.PythonExecutable) { WorkingDirectory = _package, UseShellExecute = false, CreateNoWindow = true,
                Arguments = string.Join(" ", arguments.Select(Quote)) };
            using (var child = Process.Start(start))
                if (child == null) throw new IOException("The publisher did not start.");
        }

        /// <summary>Serializes bridge requests and contains every native descendant through cancellation and reload.</summary>
        private async Task<JObject> RunAsync(string python, string script, IEnumerable<string> arguments, int timeoutSeconds, CancellationToken cancellation)
        {
            GitFlowToolDiscovery.RequireSelected(python, "Python");
            if (Interlocked.Exchange(ref _busy, 1) != 0) throw new InvalidOperationException("A GitFlow host request is already running.");
            try
            {
                using (var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellation, _stopping.Token))
                {
                    timeout.CancelAfter(TimeSpan.FromSeconds(timeoutSeconds));
                    string tool = Path.Combine(_package, "Tools~", "Queue", script);
                    if (!File.Exists(tool)) throw new FileNotFoundException("The installed GitFlow host is incomplete.", tool);
                    var start = new ProcessStartInfo { WorkingDirectory = _package, UseShellExecute = false, CreateNoWindow = true,
                        Arguments = string.Join(" ", new[] { tool }.Concat(arguments).Select(Quote)) };
                    string output = await Task.Run(() => GitFlowProcess.RunExecutable(start, python, timeout.Token), timeout.Token);
                    return JObject.Parse(output);
                }
            }
            finally { Interlocked.Exchange(ref _busy, 0); }
        }

        /// <summary>Quotes one Windows argument without evaluating shell syntax or expanding user text.</summary>
        private static string Quote(string value)
        {
            var result = new StringBuilder("\""); int slashes = 0;
            foreach (char character in value ?? "")
            {
                if (character == '\\') { slashes++; continue; }
                if (character == '"') result.Append('\\', slashes * 2 + 1).Append('"');
                else result.Append('\\', slashes).Append(character);
                slashes = 0;
            }
            return result.Append('\\', slashes * 2).Append('"').ToString();
        }

        /// <summary>Cancels this lifecycle owner's in-flight metadata/proposal children; independent processors retain their ownership.</summary>
        public void Dispose() { _stopping.Cancel(); }
    }

    /// <summary>Non-secret project preferences. No field grants source changes, inference or background execution.</summary>
    [Serializable]
    public sealed class GitFlowPreferences : IValidatedBrickSettings
    {
        public int Schema = 1;
        public string PythonExecutable = "";
        public string CodexExecutable = "";
        public string Model = "";
        public string ReasoningEffort = "";
        public string Repository = "";
        public string Remote = "origin";
        public string CaptureScope = "Assets";

        /// <summary>Rejects unsupported payloads and malformed values while allowing disconnected initial setup.</summary>
        public string ValidateSettings()
        {
            if (Schema != 1) return "Unsupported GitFlow settings format. Preserve the existing file.";
            if (new[] { PythonExecutable, CodexExecutable, Model, ReasoningEffort, Repository, Remote, CaptureScope }.Any(value => value == null || value.Length > 259 || value.Contains('\0')))
                return "GitFlow settings contain an invalid or oversized value.";
            return null;
        }
    }
}
