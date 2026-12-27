using System;
using System.ComponentModel;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Diagnostics;
using System.Windows.Forms;

sealed class Setup : Form {
    static string dest = Path.Combine(Environment.GetFolderPath(
        Environment.SpecialFolder.LocalApplicationData), @"Programs\FrameFlow");
    static bool portable, silent, ready;
    static int port = 8791;
    static readonly Color Ink = ColorTranslator.FromHtml("#352E29");
    static readonly Color Clay = ColorTranslator.FromHtml("#AF4529");
    static readonly Color Sage = ColorTranslator.FromHtml("#416853");
    static readonly Color Quiet = ColorTranslator.FromHtml("#766B62");
    static readonly Color Paper = ColorTranslator.FromHtml("#FFFCF7");
    static readonly Color Ground = ColorTranslator.FromHtml("#F4EEE6");
    Label heading, sub, title, note, path;
    Panel status, fill;
    Button act;
    BackgroundWorker worker;
    static string app { get { return Path.Combine(dest, "FrameFlow.exe"); } }

    static void Link(Environment.SpecialFolder folder) {
        var file = Path.Combine(Environment.GetFolderPath(folder), "FrameFlow.lnk");
        if (File.Exists(file)) return;
        dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        dynamic shortcut = shell.CreateShortcut(file);
        shortcut.TargetPath = app;
        shortcut.WorkingDirectory = dest;
        shortcut.Description = "Open the FrameFlow timeline in your browser";
        shortcut.Save();
    }
    static void Extract(Action<int> progress) {
        if (Directory.Exists(dest) && Directory.GetFileSystemEntries(dest).Length != 0)
            throw new IOException("This folder already contains files. Open FrameFlow from Start or select an empty folder.");
        if (dest.Length > 155) throw new IOException("Select a shorter installation path.");
        var staging = dest + ".installing-" + Guid.NewGuid().ToString("N").Substring(0, 8);
        Directory.CreateDirectory(staging);
        // The ZIP is appended directly to the executable with absolute offsets.
        // A file stream keeps the large CUDA runtime out of the managed heap.
        using (var stream = new FileStream(Application.ExecutablePath, FileMode.Open, FileAccess.Read, FileShare.Read))
        using (var zip = new ZipArchive(stream, ZipArchiveMode.Read)) {
            long total = 0, done = 0;
            int last = -1;
            foreach (var entry in zip.Entries) total += entry.Length;
            if (zip.GetEntry("FrameFlow.exe") == null || zip.GetEntry("tela/tela.exe") == null ||
                    zip.GetEntry("app/managed_tela.py") == null)
                throw new InvalidDataException("Incomplete FrameFlow package.");
            var drive = new DriveInfo(Path.GetPathRoot(staging));
            if (drive.AvailableFreeSpace < total + 8388608)
                throw new IOException("Choose a drive with at least " +
                    Math.Ceiling((total + 8388608) / 1048576.0) + " MB free.");
            foreach (var entry in zip.Entries) {
                string target = Path.GetFullPath(Path.Combine(staging, entry.FullName));
                if (!target.StartsWith(staging + "\\", StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("Invalid file in package.");
                Directory.CreateDirectory(Path.GetDirectoryName(target));
                using (var output = new FileStream(target, FileMode.CreateNew, FileAccess.Write))
                using (var input = entry.Open()) {
                    var buffer = new byte[65536];
                    int n;
                    while ((n = input.Read(buffer, 0, buffer.Length)) > 0) {
                        output.Write(buffer, 0, n);
                        done += n;
                        int pc = (int)(done * 100 / total);
                        if (pc > last) { progress(pc); last = pc; }
                    }
                    if (output.Length != entry.Length) throw new InvalidDataException("Incomplete installation files.");
                }
            }
        }
        File.WriteAllText(Path.Combine(staging, "port.txt"), port.ToString());
        if (portable) File.WriteAllText(Path.Combine(staging, "portable.txt"), "Local test profile");
        if (Directory.Exists(dest)) Directory.Delete(dest, false);
        Directory.Move(staging, dest);
        if (!portable) {
            Link(Environment.SpecialFolder.DesktopDirectory);
            Link(Environment.SpecialFolder.Programs);
        }
    }
    Label TextAt(string text, int size, Color color, bool bold, int x, int y, int w, int h) {
        var label = new Label { Text = text, Font = new Font("Segoe UI", size, bold ? FontStyle.Bold :
            FontStyle.Regular, GraphicsUnit.Pixel), ForeColor = color, BackColor = Color.Transparent,
            Bounds = new Rectangle(x, y, w, h), AutoEllipsis = true, UseMnemonic = false };
        Controls.Add(label);
        return label;
    }
    Setup() {
        Text = "FrameFlow Installation";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        BackColor = Paper;
        AutoScaleMode = AutoScaleMode.None;
        ClientSize = new Size(676, 430);
        StartPosition = FormStartPosition.CenterScreen;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MinimizeBox = MaximizeBox = false;
        Controls.Add(new PictureBox { Bounds = new Rectangle(34, 30, 56, 56),
            Image = new Icon(Icon, 64, 64).ToBitmap(), SizeMode = PictureBoxSizeMode.Zoom });
        TextAt("FrameFlow", 29, Ink, true, 99, 26, 330, 42);
        TextAt("Keyframe video editor", 16, Quiet, false, 102, 64, 332, 28);
        TextAt("Windows  x64", 16, Quiet, false, 532, 46, 140, 30);
        heading = TextAt("Install FrameFlow", 32, Ink, true, 30, 116, 610, 51);
        sub = TextAt("Includes custom Tela, the Qwen tokenizer and FFmpeg.", 20, Ink, false, 33, 174, 620, 34);
        note = TextAt("Local rendering requires a compatible NVIDIA GPU and driver.\nDownload the model weights separately.", 18, Quiet, false,
                       33, 209, 620, 52);
        title = TextAt("Install location", 16, Sage, true, 34, 266, 580, 27);
        path = TextAt(dest, 16, Ink, false, 34, 292, 609, 33);
        var browse = new Button { Text = "Change folder", ForeColor = Quiet, BackColor = Ground,
            Font = new Font("Segoe UI", 17, FontStyle.Regular, GraphicsUnit.Pixel),
            FlatStyle = FlatStyle.Flat, Bounds = new Rectangle(34, 357, 163, 45), Cursor = Cursors.Hand };
        browse.FlatAppearance.BorderSize = 0;
        browse.Click += (s,e) => {
            using (var dlg = new FolderBrowserDialog { Description = "Select an empty installation folder" })
                if (dlg.ShowDialog() == DialogResult.OK) path.Text = dest = dlg.SelectedPath;
        };
        Controls.Add(browse);
        status = new Panel { BackColor = Ground, Bounds = new Rectangle(0, 332, 676, 98) };
        fill = new Panel { BackColor = Sage, Bounds = new Rectangle(0, 332, 0, 4) };
        act = new Button { Text = "Install", Font = new Font("Segoe UI", 19, FontStyle.Bold, GraphicsUnit.Pixel),
            BackColor = Clay, ForeColor = Color.White, FlatStyle = FlatStyle.Flat,
            Bounds = new Rectangle(429, 354, 211, 51), Cursor = Cursors.Hand };
        act.FlatAppearance.BorderSize = 0;
        Controls.Add(act); Controls.Add(fill); Controls.Add(status);
        AcceptButton = act;
        worker = new BackgroundWorker { WorkerReportsProgress = true };
        FormClosing += (s,e) => { if (worker.IsBusy) e.Cancel = true; };
        worker.DoWork += (s,e) => Extract(pc => worker.ReportProgress(pc));
        worker.ProgressChanged += (s,e) => {
            fill.Width = ClientSize.Width * e.ProgressPercentage / 100;
            act.Text = "Installing  " + e.ProgressPercentage + "%";
        };
        worker.RunWorkerCompleted += (s,e) => {
            act.Enabled = true;
            if (e.Error != null) {
                MessageBox.Show(e.Error.Message, Text, MessageBoxButtons.OK, MessageBoxIcon.Warning);
                browse.Visible = true;
                heading.Text = "Install FrameFlow"; act.Text = "Install"; fill.Width = 0;
                return;
            }
            ready = true;
            heading.Text = "FrameFlow is ready";
            sub.Text = "Open the editor in your browser.";
            note.Text = "In Connections, select your H3 models folder and connect your vision server.";
            title.Text = "Installed in";
            act.Text = "Open FrameFlow";
            act.BackColor = Sage;
        };
        act.Click += (s,e) => {
            if (ready) {
                Process.Start(new ProcessStartInfo(app) { WorkingDirectory = dest });
                Close(); return;
            }
            act.Enabled = false; browse.Visible = false;
            heading.Text = "Installing FrameFlow";
            worker.RunWorkerAsync();
        };
    }
    [STAThread]
    static int Main(string[] args) {
        foreach (var arg in args) {
            if (arg.Equals("/S", StringComparison.OrdinalIgnoreCase)) silent = true;
            if (arg.Equals("/NOLINKS", StringComparison.OrdinalIgnoreCase)) portable = true;
            if (arg.StartsWith("/DIR=", StringComparison.OrdinalIgnoreCase))
                dest = Path.GetFullPath(arg.Substring(5)).TrimEnd('\\','/');
            if (arg.StartsWith("/PORT=", StringComparison.OrdinalIgnoreCase) &&
                (!int.TryParse(arg.Substring(6), out port) || port < 1024 || port > 65535)) return 2;
        }
        if (silent) {
            try { Extract(pc => {}); return 0; }
            catch (Exception ex) { Console.Error.WriteLine(ex.Message); return 1; }
        }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new Setup());
        return 0;
    }
}
