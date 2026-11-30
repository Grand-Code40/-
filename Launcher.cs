using System;
using System.Diagnostics;
using System.IO;
using System.Text.RegularExpressions;
using System.Windows.Forms;

internal static class Launcher
{
    private static string QuoteArgument(string value)
    {
        return "\"" + Regex.Replace(value, @"(\\*)""|(\\+)$", match =>
            match.Groups[1].Success ? match.Groups[1].Value + match.Groups[1].Value + "\\\""
                                    : match.Value + match.Value) + "\"";
    }

    [STAThread]
    private static void Main(string[] args)
    {
        try
        {
            string directory = AppDomain.CurrentDomain.BaseDirectory;
            string python = File.ReadAllText(Path.Combine(directory, "python-path.txt")).Trim();
            string script = Path.Combine(directory, "app.py");
            if (!File.Exists(python) || !File.Exists(script))
                throw new FileNotFoundException("Не найден Python или файл программы. Запустите Setup.cmd для восстановления.");
            var start = new ProcessStartInfo(python, "-B " + QuoteArgument(script));
            if (args.Length == 1 && File.Exists(args[0]))
                start.Arguments += " --file " + QuoteArgument(Path.GetFullPath(args[0]));
            else if (args.Length > 0)
                start.Arguments += " " + string.Join(" ", Array.ConvertAll(args, QuoteArgument));
            start.WorkingDirectory = directory;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            start.EnvironmentVariables["PYTHONUTF8"] = "1";
            start.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
            start.EnvironmentVariables["TRANSCRIBE_RUNS_ROOT"] = Path.GetFullPath(Path.Combine(directory, "..", ".."));
            Process.Start(start);
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "Транскрипция", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}
