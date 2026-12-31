// Windows desktop host. Only the packaged page can exchange messages with
// FaceKeeper, through two pipes inherited from its parent. No listening socket.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

sealed class DesktopWindow : Form
{
    const string Host = "facekeeper.invalid";
    const string Page = "https://" + Host + "/index.html";
    const string LicenseUrl = "https://github.com/deepinsight/insightface/tree/master/model_zoo";
    readonly WebView2 view = new WebView2 { Dock = DockStyle.Fill };
    readonly StreamWriter output = new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false)) { AutoFlush = true };
    bool ready;
    static readonly bool Testing = Environment.GetEnvironmentVariable("FACEKEEPER_WINDOW_TEST") == "1";
    static void Report(string message)
    {
        if (Testing) Console.Error.WriteLine(message);
    }

    [DllImport("user32.dll")]
    static extern bool SetProcessDPIAware();

    [STAThread]
    static int Main()
    {
        try {
            Report("Starting window");
            Application.SetUnhandledExceptionMode(UnhandledExceptionMode.ThrowException);
            SetProcessDPIAware();
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            var window = new DesktopWindow();
            Report("Window initialized");
            Application.Run(window);
            return 0;
        } catch (Exception e) {
            Report(e.ToString());
            return 1;
        }
    }

    DesktopWindow()
    {
        Text = "留颜 · FaceKeeper";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        MinimumSize = new Size(740, 510);
        Rectangle bounds = Screen.PrimaryScreen.WorkingArea;
        double scale;
        using (var graphics = CreateGraphics()) scale = graphics.DpiX / 96.0;
        Size = new Size(Math.Min((int)(1280 * scale), bounds.Width),
                        Math.Min((int)(850 * scale), bounds.Height));
        Controls.Add(view);
    }

    protected override async void OnShown(EventArgs args)
    {
        Report("Window shown");
        base.OnShown(args);
        try {
            var folder = AppDomain.CurrentDomain.BaseDirectory;
            CoreWebView2Environment.SetLoaderDllFolderPath(folder);
            Report("Loading WebView2");
            var env = await CoreWebView2Environment.CreateAsync(null, Environment.GetCommandLineArgs()[1]);
            Report("Runtime " + env.BrowserVersionString);
            await view.EnsureCoreWebView2Async(env);
            var web = view.CoreWebView2;
            web.Settings.AreDevToolsEnabled = false;
            web.Settings.AreDefaultContextMenusEnabled = false;
            web.Settings.IsStatusBarEnabled = false;
            web.Settings.AreBrowserAcceleratorKeysEnabled = false;
            web.SetVirtualHostNameToFolderMapping(Host, Path.GetFullPath(Path.Combine(folder, "..", "web")),
                                                  CoreWebView2HostResourceAccessKind.Deny);
            web.NavigationStarting += (s, e) => { e.Cancel = e.Uri != Page; };
            web.NewWindowRequested += (s, e) => {
                e.Handled = true;
                if (e.IsUserInitiated && e.Uri == LicenseUrl)
                    try { Process.Start(LicenseUrl); } catch (System.ComponentModel.Win32Exception) { }
            };
            web.WindowCloseRequested += (s, e) => Close();
            web.NavigationCompleted += async (s, e) => {
                Report("Document " + e.WebErrorStatus);
                if (!e.IsSuccess && !ready) { Close(); return; }
                if (Testing) {
                    try {
                        await web.CallDevToolsProtocolMethodAsync("Network.enable", "{}");
                        await web.CallDevToolsProtocolMethodAsync("Network.emulateNetworkConditions",
                            @"{""offline"":true,""latency"":0,""downloadThroughput"":0,""uploadThroughput"":0}");
                        Report("Offline mode requested");
                    } catch (Exception issue) { Report(issue.ToString()); }
                }
            };
            web.WebMessageReceived += (s, e) => {
                if (e.Source != Page || web.Source != Page) return;
                string line = e.TryGetWebMessageAsString();
                if (line == null || line.IndexOfAny(new[] { '\r', '\n' }) >= 0) return;
                try {
                    if (!ready) { Report("Message received"); output.WriteLine("ready"); ready = true; }
                    output.WriteLine(line);
                } catch (IOException) { Close(); }
            };
            web.Navigate(Page);
            // Read responses away from the UI thread, including large previews.
            using (var input = new StreamReader(Console.OpenStandardInput(), Encoding.UTF8)) {
                while (!IsDisposed) {
                    var line = await Task.Run(() => input.ReadLine());
                    if (line == null || line == "quit" || IsDisposed) break;
                    web.PostWebMessageAsJson(line);
                }
            }
        } catch (Exception e) {
            Report(e.ToString());
        }
        if (!IsDisposed) Close();
    }
}
