using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class Launcher
{
    [STAThread]
    private static void Main(string[] args)
    {
        try
        {
            string directory = AppDomain.CurrentDomain.BaseDirectory;
            string python = File.ReadAllText(Path.Combine(directory, "python-path.txt")).Trim();
            string script = Path.Combine(directory, "app.py");
            if (!File.Exists(python) || !File.Exists(script))
                throw new FileNotFoundException("Не найден Python или файл программы. Запустите build_app.ps1 для восстановления.");
            var start = new ProcessStartInfo(python, "-B \"" + script + "\"");
            if (args.Length > 0 && File.Exists(args[0]))
                start.Arguments += " --file \"" + args[0] + "\"";
            start.WorkingDirectory = directory;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            start.EnvironmentVariables["PYTHONUTF8"] = "1";
            start.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
            Process.Start(start);
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "Транскрипция", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}
