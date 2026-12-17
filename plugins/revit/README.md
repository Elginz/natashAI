# natashAI Revit Add-in (Phase 2)

Multi-targeted C# Revit plugin (`net48` for Revit 2024 and earlier, `net8.0-windows` for Revit 2025+) hosting the shared natashAI Compliance Copilot inside a native Revit `DockablePane` via Microsoft WebView2.

## Architecture
- **Zero duplicated regulatory rules:** All SCDF Fire Code 2023, BCA Accessibility 2025, and BCA Approved Document logic runs inside the local/cloud natashAI FastAPI server (`http://localhost:8785`).
- **Shared React UI:** `WebViewPane.xaml.cs` loads `http://localhost:8785/?mode=plugin`, which renders `ComplianceChat.tsx` full-bleed and routes click events through `hostBridge.ts` -> `window.chrome.webview.postMessage`.
- **Export-Time `IfcGuidMapper`:** Captures `IfcGuid -> (ElementId, UniqueId, ParentId)` across normal elements, split `OST_Stairs` runs/landings, and curtain wall panels so clicking any finding reliably selects and zooms the exact Revit element via `ExternalEvent`.

## Build Instructions (Windows)
```powershell
dotnet build SgArchPilot.Revit.csproj -p:RevitApiDir="C:\Program Files\Autodesk\Revit 2025" -f net8.0-windows
# Or for Revit 2024:
dotnet build SgArchPilot.Revit.csproj -p:RevitApiDir="C:\Program Files\Autodesk\Revit 2024" -f net48
```
