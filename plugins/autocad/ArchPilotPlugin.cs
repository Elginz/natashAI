using System;
using System.Drawing;
using System.IO;
using System.Net.Http;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows.Forms.Integration;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.EditorInput;
using Autodesk.AutoCAD.Geometry;
using Autodesk.AutoCAD.Runtime;
using Autodesk.AutoCAD.Windows;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.Wpf;

[assembly: CommandClass(typeof(SgArchPilot.AutoCAD.ArchPilotPlugin))]

namespace SgArchPilot.AutoCAD
{
    /// <summary>
    /// AutoCAD PaletteSet plugin hosting natashAI WebView2 (?mode=plugin),
    /// active-drawing DXF export to the local compliance API, and native
    /// Editor.SetCurrentView coordinate zoom bridge.
    /// Zero regulatory rules live in this plugin.
    /// </summary>
    public sealed class ArchPilotPlugin : IExtensionApplication
    {
        private static readonly Guid PaletteGuid = new Guid("A41D02C9-11F4-4D72-89E0-D4208785ACAD");
        private static readonly HttpClient Http = new HttpClient();
        private PaletteSet? _paletteSet;
        private WebView2? _webView;
        private const string ServerBase = "http://localhost:8785";

        public void Initialize()
        {
            // Deferred UI initialization via NATASHAI command
        }

        public void Terminate()
        {
            _paletteSet?.Dispose();
        }

        [CommandMethod("NATASHAI")]
        public void OpenCompliancePalette()
        {
            if (_paletteSet == null)
            {
                _paletteSet = new PaletteSet("natashAI Compliance", PaletteGuid)
                {
                    Style = PaletteSetStyles.ShowCloseButton | PaletteSetStyles.ShowAutoHideButton,
                    MinimumSize = new Size(380, 520),
                };

                _webView = new WebView2();
                var host = new ElementHost
                {
                    Dock = System.Windows.Forms.DockStyle.Fill,
                    Child = _webView,
                };
                _paletteSet.Add("natashAI", host);
                _ = InitWebViewAsync(_webView);
            }

            _paletteSet.Visible = true;
        }

        [CommandMethod("NATASHAI_AUDIT")]
        public async void ExportActiveDxfAndAudit()
        {
            Document doc = Application.DocumentManager.MdiActiveDocument;
            if (doc == null) return;

            Editor ed = doc.Editor;
            string tempDxf = Path.Combine(Path.GetTempPath(), $"natashAI_{Guid.NewGuid():N}.dxf");
            try
            {
                doc.Database.DxfOut(tempDxf, 16, DwgVersion.AC1024);
                using var form = new MultipartFormDataContent();
                using var fs = File.OpenRead(tempDxf);
                form.Add(new StreamContent(fs), "file", Path.GetFileName(doc.Name) + ".dxf");

                HttpResponseMessage resp = await Http.PostAsync($"{ServerBase}/api/projects/upload", form);
                resp.EnsureSuccessStatusCode();
                ed.WriteMessage("\n[natashAI] Exported active drawing to compliance engine.\n");
            }
            catch (System.Exception ex)
            {
                ed.WriteMessage($"\n[natashAI] Upload failed: {ex.Message}\n");
            }
            finally
            {
                if (File.Exists(tempDxf)) File.Delete(tempDxf);
            }
        }

        private async Task InitWebViewAsync(WebView2 webView)
        {
            await webView.EnsureCoreWebView2Async();
            webView.CoreWebView2.WebMessageReceived += OnWebMessageReceived;
            webView.Source = new Uri($"{ServerBase}/?mode=plugin");
        }

        private void OnWebMessageReceived(object? sender, CoreWebView2WebMessageReceivedEventArgs e)
        {
            try
            {
                using JsonDocument doc = JsonDocument.Parse(e.WebMessageAsJson);
                JsonElement root = doc.RootElement;
                if (!root.TryGetProperty("type", out JsonElement typeEl)) return;
                if (typeEl.GetString() != "NATASHAI_FOCUS_ELEMENT") return;

                if (!root.TryGetProperty("payload", out JsonElement payload)) return;
                if (payload.TryGetProperty("worldPointMm", out JsonElement ptEl) &&
                    ptEl.ValueKind == JsonValueKind.Array &&
                    ptEl.GetArrayLength() >= 2)
                {
                    double x = ptEl[0].GetDouble();
                    double y = ptEl[1].GetDouble();
                    ZoomEditorToPoint(x, y);
                }
            }
            catch
            {
                // Safely ignore malformed messages
            }
        }

        private static void ZoomEditorToPoint(double xMm, double yMm, double viewSpanMm = 4500.0)
        {
            Document? doc = Application.DocumentManager.MdiActiveDocument;
            if (doc == null) return;

            Editor ed = doc.Editor;
            using var view = new ViewTableRecord
            {
                CenterPoint = new Point2d(xMm, yMm),
                Height = viewSpanMm,
                Width = viewSpanMm * 1.4,
            };
            ed.SetCurrentView(view);
        }
    }
}
