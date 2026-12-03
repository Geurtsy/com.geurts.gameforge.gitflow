// IMPORTANT: Follow the manifest-selected Geurts Technical and Folder Structure techniques.
using Geurts.GameForge.GitFlow.Editor;
using NUnit.Framework;
using UnityEngine;
using UnityEngine.UIElements;

namespace Geurts.GameForge.GitFlow.Tests
{
    /// <summary>Checks installed help and the disclosures used by publisher confirmations.</summary>
    public sealed class GitFlowHelpTests
    {
        /// <summary>Separates disabled repair from new and saved authorization with accurate budget and account disclosure.</summary>
        [Test]
        public void RepairConfirmationMatchesSelectedPolicy()
        {
            var preferences = new GitFlowPreferences { Model = "fixture-model", ReasoningEffort = "high" };
            Assert.That(GitFlowControls.DescribeRepair(false, preferences), Is.EqualTo("Automatic repair is disabled."));
            string newPolicy = GitFlowControls.DescribeRepair(true, preferences);
            string savedPolicy = GitFlowControls.DescribeRepair(true, null);
            foreach (string notice in new[] { newPolicy, savedPolicy })
            {
                Assert.That(notice, Does.Contain("account allowance"));
                Assert.That(notice, Does.Contain("original three-hour window from the first attempt"));
                Assert.That(notice, Does.Contain("after restarts or model changes"));
                Assert.That(notice, Does.Contain("Independent review and required checks"));
            }
            Assert.That(newPolicy, Does.Contain("fixture-model").And.Contain("high"));
            Assert.That(savedPolicy, Does.Contain("saved policy").And.Not.Contain("fixture-model"));
        }

        /// <summary>Builds the native help view and verifies it exposes the entire installed guide without queue actions.</summary>
        [Test]
        public void HelpViewDisplaysInstalledGuideInsideUnity()
        {
            var window = ScriptableObject.CreateInstance<GitFlowHelp>();
            try
            {
                window.CreateGUI();
                var field = window.rootVisualElement.Q<TextField>("gitflow-help-content");
                Assert.That(field, Is.Not.Null);
                Assert.That(field.isReadOnly, Is.True);
                Assert.That(field.value, Is.EqualTo(GitFlowHelp.ReadGuide()));
                Assert.That(field.value, Does.Contain("Queue local changes"));
                Assert.That(field.value, Does.Contain("Queued does not mean delivered"));
            }
            finally { Object.DestroyImmediate(window); }
        }
    }
}
