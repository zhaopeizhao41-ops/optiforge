// Native zero-console Windows GUI launcher for OptiForge Studio.
// Compiled via Windows built-in csc.exe into "OptiForge Studio.exe" with desktop/icon.ico.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

static class OptiForgeStudioLauncher
{
    static string QuoteArg(string arg)
    {
        if (string.IsNullOrEmpty(arg)) return "\"\"";
        if (arg.IndexOfAny(new[] { ' ', '\t', '"', '\n' }) < 0) return arg;
        return "\"" + arg.Replace("\\\"", "\\\\\"").Replace("\"", "\\\"") + "\"";
    }

    [STAThread]
    static int Main(string[] args)
    {
        try
        {
            string root = Path.GetDirectoryName(Application.ExecutablePath);
            string desktopDir = Path.Combine(root, "desktop");
            string electronExe = Path.Combine(desktopDir, "node_modules", "electron", "dist", "electron.exe");
            string distIndex = Path.Combine(root, "frontend", "dist", "index.html");
            string venvPy = Path.Combine(root, ".venv", "Scripts", "python.exe");

            bool useWeb = false;
            var forward = new List<string>();
            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i];
                if (a == "--web")
                {
                    useWeb = true;
                    continue;
                }
                if (i == 0 && !a.StartsWith("-") && File.Exists(a))
                {
                    forward.Add("--model");
                    forward.Add(Path.GetFullPath(a));
                    continue;
                }
                forward.Add(a);
            }

            if (useWeb)
            {
                string py = File.Exists(venvPy) ? venvPy : "python";
                var webArgs = new List<string> { "-B", Path.Combine(root, "optiforge.py"), "--web" };
                webArgs.AddRange(forward);
                var psi = new ProcessStartInfo(py, string.Join(" ", webArgs.ConvertAll(QuoteArg)))
                {
                    WorkingDirectory = root,
                    UseShellExecute = false,
                    CreateNoWindow = false,
                };
                Process.Start(psi);
                return 0;
            }

            // Fast zero-console path: Electron + built dist already ready
            if (File.Exists(electronExe) && File.Exists(distIndex))
            {
                var eArgs = new List<string> { desktopDir };
                if (forward.Count > 0)
                {
                    eArgs.Add("--");
                    eArgs.AddRange(forward);
                }
                var psi = new ProcessStartInfo(electronExe, string.Join(" ", eArgs.ConvertAll(QuoteArg)))
                {
                    WorkingDirectory = desktopDir,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                };
                bool waitExit = forward.Contains("--smoke-test");
                var p = Process.Start(psi);
                if (waitExit && p != null)
                {
                    p.WaitForExit();
                    return p.ExitCode;
                }
                return 0;
            }

            // Self-healing fallback: build frontend / install Electron via start-desktop.ps1
            string psScript = Path.Combine(root, "start-desktop.ps1");
            var psArgs = new List<string>
            {
                "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", psScript
            };
            var fallbackPsi = new ProcessStartInfo("powershell.exe", string.Join(" ", psArgs.ConvertAll(QuoteArg)))
            {
                WorkingDirectory = root,
                UseShellExecute = false,
                CreateNoWindow = false,
            };
            Process.Start(fallbackPsi);
            return 0;
        }
        catch (Exception ex)
        {
            MessageBox.Show(
                "Failed to launch OptiForge Studio:\n\n" + ex.Message,
                "OptiForge Studio",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return 1;
        }
    }
}
