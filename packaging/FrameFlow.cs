using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32.SafeHandles;

class FrameFlow {
    static string root = AppDomain.CurrentDomain.BaseDirectory;
    static string file = Path.Combine(root, "port.txt");
    static string url;
    static bool quiet;
    static bool hidden;
    static Process server;
    static SafeFileHandle children;
    static string folder;
    static string log;

    // The tray owns just this editor and its descendants. Never attach the
    // browser, a separately launched Tela or another user's inference server.
    [StructLayout(LayoutKind.Sequential)]
    struct Limits {
        public long ProcessTime, JobTime;
        public uint Flags;
        public UIntPtr MinimumWorkingSet, MaximumWorkingSet;
        public uint ProcessLimit;
        public UIntPtr Affinity;
        public uint Priority, Scheduling;
        public ulong Reads, Writes, Other, ReadBytes, WriteBytes, OtherBytes;
        public UIntPtr ProcessMemory, JobMemory, PeakProcessMemory, PeakJobMemory;
    }
    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern SafeFileHandle CreateJobObject(IntPtr attributes, string name);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool SetInformationJobObject(SafeFileHandle job, int kind, ref Limits limits, int length);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool AssignProcessToJobObject(SafeFileHandle job, IntPtr child);

    static void StartEditor(ProcessStartInfo info) {
        const int ExtendedLimitInformation = 9;
        const uint KillOnJobClose = 0x2000;
        children = CreateJobObject(IntPtr.Zero, null);
        var limits = new Limits { Flags = KillOnJobClose };
        if (children.IsInvalid || !SetInformationJobObject(children, ExtendedLimitInformation,
                ref limits, Marshal.SizeOf(typeof(Limits))))
            throw new Win32Exception(Marshal.GetLastWin32Error());
        server = Process.Start(info);
        // Python waits for this byte. If the tray dies before assignment the
        // pipe closes and no editor or GPU worker can become orphaned.
        if (!AssignProcessToJobObject(children, server.Handle))
            throw new Win32Exception(Marshal.GetLastWin32Error());
        server.StandardInput.BaseStream.WriteByte(1);
        server.StandardInput.Close();
    }
    static void Open() {
        Process.Start(new ProcessStartInfo(url) { UseShellExecute = true });
    }
    static int FreePort(int preferred) {
        TcpListener t = new TcpListener(IPAddress.Loopback, preferred);
        try {
            t.ExclusiveAddressUse = true;
            t.Start();
            return ((IPEndPoint)t.LocalEndpoint).Port;
        } catch (SocketException) {
            if (preferred == 0) throw;
            return FreePort(0);
        } finally { t.Stop(); }
    }
    static void Start(int requested) {
        int port = FreePort(requested);
        url = "http://127.0.0.1:" + port + "/";
        Directory.CreateDirectory(folder);
        log = Path.Combine(folder, "server.log");
        var info = new ProcessStartInfo(Path.Combine(root, @"python\python.exe"),
            "-B -X utf8 -c \"import runpy,sys; sys.stdin.buffer.read(1) and " +
            "runpy.run_module('server',run_name='__main__')\" --port " + port) {
            CreateNoWindow = true, UseShellExecute = false, WorkingDirectory = Path.Combine(root, "app"),
            RedirectStandardInput = true, RedirectStandardError = true, StandardErrorEncoding = Encoding.UTF8
        };
        var env = info.EnvironmentVariables;
        env["FRAMEFLOW_BUNDLE"] = root.TrimEnd('\\');
        env["PATH"] = Path.Combine(root, @"ffmpeg\bin") + ";" + env["PATH"];
        if (hidden || String.IsNullOrEmpty(env["FRAMEFLOW_CONFIG"]))
            env["FRAMEFLOW_CONFIG"] = Path.Combine(folder, "settings.local.json");
        if (hidden || String.IsNullOrEmpty(env["FRAMEFLOW_HOME"]))
            env["FRAMEFLOW_HOME"] = Path.Combine(folder, "projects");
        File.WriteAllText(log, DateTime.Now + "   " + url + Environment.NewLine);
        StartEditor(info);
        server.ErrorDataReceived += (sender,e) => {
            if (e.Data != null) try { File.AppendAllText(log, e.Data + Environment.NewLine); } catch (IOException) {}
        };
        server.BeginErrorReadLine();
        for (int i = 0; i < 140 && !server.HasExited; i++) {
            try {
                HttpWebRequest r = (HttpWebRequest)WebRequest.Create(url);
                r.Proxy = null;
                r.Timeout = 500;
                r.AllowAutoRedirect = false;
                using (var res = r.GetResponse())
                using (var sr = new StreamReader(res.GetResponseStream())) {
                    if (sr.ReadToEnd().Contains("<title>FrameFlow</title>") && !server.HasExited) return;
                }
            } catch (WebException) {}
            Thread.Sleep(150);
        }
        throw new Exception("FrameFlow could not start. See " + log);
    }
    static void Stop() {
        if (children != null) children.Dispose();
        if (server != null && !server.HasExited) {
            if (!server.WaitForExit(1000)) {
                try { server.Kill(); server.WaitForExit(5000); } catch (InvalidOperationException) {}
            }
        }
    }
    [STAThread]
    static int Main(string[] args) {
        string name;
        using (var sha = SHA256.Create())
            name = @"Local\FrameFlow-" + BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(root.ToUpperInvariant())));
        bool stop = false;
        hidden = File.Exists(Path.Combine(root, "portable.txt"));
        folder = hidden ? Path.Combine(root, "userdata") : Path.Combine(Environment.GetFolderPath(
            Environment.SpecialFolder.LocalApplicationData), "FrameFlow");
        int port = Int32.Parse(File.ReadAllText(file));
        foreach (string arg in args) {
            if (arg.Equals("/NOOPEN", StringComparison.OrdinalIgnoreCase)) quiet = true;
            if (arg.Equals("/EXIT", StringComparison.OrdinalIgnoreCase)) stop = true;
            if (arg.StartsWith("/PORT=", StringComparison.OrdinalIgnoreCase)) port = Int32.Parse(arg.Substring(6));
        }
        bool first;
        using (var mutex = new Mutex(true, name, out first))
        using (var open = new EventWaitHandle(false, EventResetMode.AutoReset, name + "-open"))
        using (var end = new EventWaitHandle(false, EventResetMode.AutoReset, name + "-exit")) {
            if (stop) { end.Set(); return 0; }
            if (!first) { if (!quiet) open.Set(); return 0; }
            try {
                Application.EnableVisualStyles();
                Start(port);
                using (var tray = new NotifyIcon())
                using (var menu = new ContextMenuStrip())
                using (var timer = new System.Windows.Forms.Timer()) {
                    tray.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
                    tray.Text = "FrameFlow   " + url;
                    menu.Items.Add("Open FrameFlow", null, (s,e) => Open());
                    menu.Items.Add("Open data folder", null, (s,e) => Process.Start(folder));
                    menu.Items.Add("Quit FrameFlow", null, (s,e) => Application.Exit());
                    tray.ContextMenuStrip = menu;
                    tray.DoubleClick += (s,e) => Open();
                    tray.Visible = true;
                    timer.Interval = 300;
                    timer.Tick += (s,e) => {
                        if (end.WaitOne(0) || server.HasExited) Application.Exit();
                        else if (open.WaitOne(0)) Open();
                    };
                    timer.Start();
                    if (!quiet) Open();
                    Application.Run();
                    tray.Visible = false;
                }
                return 0;
            } catch (Exception ex) {
                if (!quiet) MessageBox.Show(ex.Message, "FrameFlow", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            } finally { Stop(); }
        }
    }
}
