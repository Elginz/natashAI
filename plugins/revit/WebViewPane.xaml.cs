using System;
using System.Collections.Generic;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using Autodesk.Revit.UI;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.Wpf;

namespace SgArchPilot.Revit
{
    /// <summary>
    /// WPF DockablePane hosting the shared natashAI ComplianceChat UI (?mode=plugin)
    /// inside Microsoft WebView2 and forwarding focus events via Revit ExternalEvent.
    /// </summary>
    public sealed class WebViewPane : Page, IDockablePaneProvider
    {
        private readonly WebView2 _webView;
        private readonly SelectionExternalEventHandler _selectionHandler;
        private readonly ExternalEvent _selectionEvent;
        private readonly string _endpointUrl;

        public WebViewPane(
            SelectionExternalEventHandler selectionHandler,
            ExternalEvent selectionEvent,
            string endpointUrl = "http://localhost:8785/?mode=plugin")
        {
            _selectionHandler = selectionHandler;
            _selectionEvent = selectionEvent;
            _endpointUrl = endpointUrl;

            _webView = new WebView2
            {
                HorizontalAlignment = HorizontalAlignment.Stretch,
                VerticalAlignment = VerticalAlignment.Stretch,
            };

            Content = _webView;
            Loaded += OnPaneLoaded;
        }

        public void SetupDockablePane(DockablePaneProviderData data)
        {
            data.FrameworkElement = this;
            data.InitialState = new DockablePaneState
            {
                DockPosition = DockPosition.Right,
                MinimumWidth = 380,
                MinimumHeight = 520,
            };
        }

        private async void OnPaneLoaded(object sender, RoutedEventArgs e)
        {
            Loaded -= OnPaneLoaded;
            await _webView.EnsureCoreWebView2Async();
            _webView.CoreWebView2.WebMessageReceived += OnWebMessageReceived;
            _webView.Source = new Uri(_endpointUrl);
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
                if (!payload.TryGetProperty("ifcGuids", out JsonElement guidsEl)) return;

                var guids = new List<string>();
                foreach (JsonElement item in guidsEl.EnumerateArray())
                {
                    string? g = item.GetString();
                    if (!string.IsNullOrWhiteSpace(g)) guids.Add(g);
                }

                if (guids.Count > 0)
                {
                    _selectionHandler.QueueSelection(guids);
                    _selectionEvent.Raise();
                }
            }
            catch
            {
                // Ignore malformed host bridge payloads safely
            }
        }
    }
}
