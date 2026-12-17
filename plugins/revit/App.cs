using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Autodesk.Revit.DB;
using Autodesk.Revit.UI;

namespace SgArchPilot.Revit
{
    /// <summary>
    /// Thin Revit IExternalApplication hosting the natashAI WebView2 DockablePane.
    /// Contains zero regulatory thresholds or rules — all checks run in the shared API.
    /// </summary>
    public sealed class App : IExternalApplication
    {
        public static readonly DockablePaneId PaneId =
            new DockablePaneId(new Guid("6E4B9D2A-7B11-4F90-9A14-2B87E15E8785"));

        public static IfcGuidMapper GuidMapper { get; } = new IfcGuidMapper();

        private SelectionExternalEventHandler? _selectionHandler;
        private ExternalEvent? _selectionEvent;
        private WebViewPane? _pane;

        public Result OnStartup(UIControlledApplication application)
        {
            _selectionHandler = new SelectionExternalEventHandler(GuidMapper);
            _selectionEvent = ExternalEvent.Create(_selectionHandler);
            _pane = new WebViewPane(_selectionHandler, _selectionEvent);

            application.RegisterDockablePane(
                PaneId,
                "natashAI Compliance",
                _pane);

            return Result.Succeeded;
        }

        public Result OnShutdown(UIControlledApplication application)
        {
            return Result.Succeeded;
        }
    }

    /// <summary>
    /// Marshals element selection and viewport zoom from WebView2 onto the Revit API thread.
    /// </summary>
    public sealed class SelectionExternalEventHandler : IExternalEventHandler
    {
        private readonly IfcGuidMapper _mapper;
        private readonly object _gate = new object();
        private List<string> _pendingGuids = new List<string>();

        public SelectionExternalEventHandler(IfcGuidMapper mapper)
        {
            _mapper = mapper;
        }

        public void QueueSelection(IEnumerable<string> ifcGuids)
        {
            lock (_gate)
            {
                _pendingGuids = ifcGuids.Where(g => !string.IsNullOrWhiteSpace(g)).Distinct().ToList();
            }
        }

        public void Execute(UIApplication app)
        {
            UIDocument? uidoc = app.ActiveUIDocument;
            if (uidoc == null) return;

            List<string> guids;
            lock (_gate)
            {
                guids = new List<string>(_pendingGuids);
            }

            if (guids.Count == 0) return;

            var resolvedIds = new List<ElementId>();
            foreach (string guid in guids)
            {
                if (_mapper.TryResolve(uidoc.Document, guid, out ElementId? elemId) && elemId != null)
                {
                    resolvedIds.Add(elemId);
                }
            }

            if (resolvedIds.Count == 0) return;

            uidoc.Selection.SetElementIds(resolvedIds);
            uidoc.ShowElements(resolvedIds);
        }

        public string GetName() => "natashAI Focus Element Selection";
    }
}
