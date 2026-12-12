// IMPORTANT: This script must comply with GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsTechnicalTechnique.md and folder placement rules in GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsFolderStructureTechnique.md.
using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Text.RegularExpressions;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using UnityEditor;
using UnityEditor.Compilation;
using Geurts.GameForge.Compatibility.Editor;
using PackageInfo = UnityEditor.PackageManager.PackageInfo;

namespace Geurts.GameForge.GitFlow.Editor
{
    /// <summary>Native batch-only version and compilation adapters for the isolated owned publisher.</summary>
    public static class GitFlowNativeGate
    {
        private static readonly List<CompilerMessage> _messages = new List<CompilerMessage>();
        private static string _evidence, _run, _candidate, _compatibilityRoot;
        private static int _assemblies;
        private static bool _compilationStarted;

        /// <summary>Forces full script compilation so a warm Library cannot hide previously cached compiler warnings.</summary>
        public static void BeginCompilation()
        {
            RequireBatch();
            RequireCompilationProtocol();
            BeginCompilation(Argument("-gitFlowEvidence"), Argument("-gitFlowRun"), Argument("-gitFlowCandidate"));
        }

        /// <summary>Starts the same compiler pipeline for both native entry points.</summary>
        private static void BeginCompilation(string evidence, string run, string candidate)
        {
            _evidence = evidence; _run = run; _candidate = candidate;
            Directory.CreateDirectory(_evidence); _messages.Clear(); _assemblies = 0; _compilationStarted = false;
            _compatibilityRoot = PackageInfo.FindForAssembly(typeof(CompatibilityPreflight).Assembly)?.resolvedPath;
            if (string.IsNullOrEmpty(_compatibilityRoot)) throw new InvalidOperationException("Resolve the required Compatibility package before full compilation.");
            CompilationPipeline.compilationStarted += StartCompilation;
            CompilationPipeline.assemblyCompilationFinished += CollectCompilation;
            CompilationPipeline.compilationFinished += FinishCompilation;
            CompilationPipeline.RequestScriptCompilation(RequestScriptCompilationOptions.CleanBuildCache);
        }

        /// <summary>Records the requested pipeline start before accepting its later completion callback.</summary>
        private static void StartCompilation(object context) { _compilationStarted = true; }

        /// <summary>Retains every compiler message emitted by each assembly in this explicit full pass.</summary>
        private static void CollectCompilation(string assembly, CompilerMessage[] messages)
        {
            _assemblies++; _messages.AddRange(messages);
        }

        /// <summary>Writes the exact-run diagnostic result only after the full compilation pipeline finishes.</summary>
        private static void FinishCompilation(object context)
        {
            CompilationPipeline.compilationStarted -= StartCompilation;
            CompilationPipeline.assemblyCompilationFinished -= CollectCompilation;
            CompilationPipeline.compilationFinished -= FinishCompilation;
            int warnings = _messages.Count(item => item.type == CompilerMessageType.Warning);
            int errors = _messages.Count(item => item.type == CompilerMessageType.Error) + (!_compilationStarted ? 1 : 0);
            int expectedAssemblies = CompilationPipeline.GetAssemblies().Length;
            File.WriteAllText(Path.Combine(_evidence, "diagnostics.json"), JsonConvert.SerializeObject(new
            {
                complete_matching_diagnostics = _messages.Select(item => item.file + "(" + item.line + "," + item.column + "): " + item.type + " " + item.message).ToArray(),
                observed_assembly_callbacks = _assemblies, full_script_rebuild_requested = true
            }));
            File.WriteAllText(Path.Combine(_evidence, "compilation.json"), JsonConvert.SerializeObject(new
            {
                run = _run, candidate = _candidate, status = "native_pipeline_completed", observed_warnings = warnings, observed_errors = errors,
                observed_assembly_callbacks = _assemblies, expected_assemblies = expectedAssemblies,
                pipeline_started = _compilationStarted, full_script_rebuild_requested = true, unity = UnityEngine.Application.unityVersion,
                compatibility_package_root = _compatibilityRoot, compatibility_version = CompatibilityPreflight.PackageVersion
            }));
            EditorApplication.Exit(errors == 0 && warnings == 0 && expectedAssemblies > 0 ? 0 : 2);
        }

        /// <summary>Writes the assigned player version through Unity's supported API; never rewrites serialized YAML.</summary>
        public static void SynchronizeVersion()
        {
            RequireBatch();
            string version = Argument("-gitFlowVersion");
            SaveVersion(version);
            if (!Environment.GetCommandLineArgs().Contains("-gitFlowVersionProofProtocol")) return;
            RequireVersionProofProtocol();
            WriteVersionProof(Argument("-gitFlowEvidence"), version);
        }

        /// <summary>Saves the version and waits for the controller to supply the exact committed candidate.</summary>
        public static void StampAndCompile()
        {
            RequireBatch();
            RequireCompilationProtocol();
            RequireVersionProofProtocol();
            if (Argument("-gitFlowJoinedProtocol") != "1")
                throw new ArgumentException("Unsupported joined compilation protocol.");
            string evidence = Argument("-gitFlowEvidence");
            string run = Argument("-gitFlowRun");
            string version = Argument("-gitFlowVersion");
            if (!Regex.IsMatch(run, @"\A[0-9a-f]{32}\z"))
                throw new ArgumentException("Invalid joined compilation run.");
            Directory.CreateDirectory(evidence);
            string permit = Path.Combine(evidence, "joined-candidate.json");
            string proof = Path.Combine(evidence, "version-proof.json");
            if (File.Exists(permit) || File.Exists(proof))
                throw new InvalidOperationException("Select a fresh evidence directory for joined compilation.");
            SaveVersion(version);
            WriteVersionProof(evidence, version, run);
            double deadline = EditorApplication.timeSinceStartup + 150;
            EditorApplication.CallbackFunction waitForPermit = null;
            waitForPermit = () =>
            {
                if (!File.Exists(permit) && EditorApplication.timeSinceStartup < deadline) return;
                EditorApplication.update -= waitForPermit;
                try
                {
                    if (EditorApplication.timeSinceStartup >= deadline)
                        throw new InvalidOperationException("The joined candidate permit deadline expired.");
                    var approval = JObject.Parse(File.ReadAllText(permit), new JsonLoadSettings
                    {
                        DuplicatePropertyNameHandling = DuplicatePropertyNameHandling.Error
                    });
                    string candidate = approval.Value<string>("candidate");
                    if (approval.Count != 4 || approval["protocol"]?.Type != JTokenType.Integer ||
                        approval.Value<int>("protocol") != 1 || approval["run"]?.Type != JTokenType.String ||
                        approval.Value<string>("run") != run || approval["version"]?.Type != JTokenType.String ||
                        approval.Value<string>("version") != version || approval["candidate"]?.Type != JTokenType.String ||
                        !Regex.IsMatch(candidate ?? "", @"\A[0-9a-f]{40}\z") || PlayerSettings.bundleVersion != version)
                        throw new InvalidOperationException("The joined candidate permit does not match this run and version.");
                    BeginCompilation(evidence, run, candidate);
                }
                catch (Exception error)
                {
                    UnityEngine.Debug.LogError("GitFlow joined compilation refused the candidate permit. " + error.Message);
                    EditorApplication.Exit(3);
                }
            };
            EditorApplication.update += waitForPermit;
        }

        /// <summary>Assigns and saves the project version using Unity's PlayerSettings API.</summary>
        private static void SaveVersion(string version)
        {
            if (!Regex.IsMatch(version, @"^\d+\.\d+\.\d+$"))
                throw new ArgumentException("Invalid assigned version.");
            PlayerSettings.bundleVersion = version;
            AssetDatabase.SaveAssets();
        }

        /// <summary>Writes the legacy proof or atomically publishes a joined proof bound to the run.</summary>
        private static void WriteVersionProof(string evidence, string version, string run = null)
        {
            Directory.CreateDirectory(evidence);
            if (PlayerSettings.bundleVersion != version)
                throw new InvalidOperationException("Unity did not retain the assigned player version.");
            string path = Path.Combine(evidence, "version-proof.json");
            var proof = JObject.FromObject(new
            {
                protocol = 1, version, project = Path.GetFullPath(Path.Combine(UnityEngine.Application.dataPath, "..")),
                unity = UnityEngine.Application.unityVersion, api = "PlayerSettings.bundleVersion"
            });
            if (run == null)
            {
                File.WriteAllText(path, proof.ToString(Formatting.None));
                return;
            }
            proof["run"] = run;
            string staged = path + ".pending";
            using (var file = new FileStream(staged, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            using (var writer = new StreamWriter(file))
                writer.Write(proof.ToString(Formatting.None));
            File.Move(staged, path);
        }

        /// <summary>Requires the supported native version proof protocol.</summary>
        private static void RequireVersionProofProtocol()
        {
            if (Argument("-gitFlowVersionProofProtocol") != "1")
                throw new ArgumentException("Unsupported native version proof protocol.");
        }

        /// <summary>Requires the supported native full compilation protocol.</summary>
        private static void RequireCompilationProtocol()
        {
            if (Argument("-gitFlowCompilationProtocol") != "1")
                throw new ArgumentException("Unsupported full compilation protocol.");
        }

        /// <summary>Rejects interactive/live invocation and permits only an explicitly selected batch project.</summary>
        private static void RequireBatch()
        {
            if (!UnityEngine.Application.isBatchMode) throw new InvalidOperationException("GitFlow native gates are restricted to isolated batch projects.");
        }

        /// <summary>Requires exactly one explicit value for a fixed host argument.</summary>
        private static string Argument(string name)
        {
            string[] arguments = Environment.GetCommandLineArgs();
            int[] indexes = arguments.Select((value, index) => new { value, index }).Where(item => item.value == name).Select(item => item.index).ToArray();
            if (indexes.Length != 1 || indexes[0] + 1 >= arguments.Length) throw new ArgumentException("Missing or repeated " + name);
            return arguments[indexes[0] + 1];
        }
    }
}
