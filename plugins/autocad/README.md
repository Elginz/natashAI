# natashAI AutoCAD Plugin (Phase 2)

Multi-targeted C# AutoCAD plugin (`net48` for AutoCAD 2024 and earlier, `net8.0-windows` for AutoCAD 2025+) hosting the shared natashAI Compliance Copilot inside a native `PaletteSet` via Microsoft WebView2.

## Commands
- `NATASHAI`: Opens the docked natashAI Compliance palette (`http://localhost:8785/?mode=plugin`).
- `NATASHAI_AUDIT`: Exports the active AutoCAD modelspace to DXF and uploads it to the local natashAI engine for deterministic audit.
- **Native Coordinate Zoom:** Clicking any compliance finding inside the WebView2 palette sends `NATASHAI_FOCUS_ELEMENT` via `hostBridge.ts`, calling `Editor.SetCurrentView` to zoom AutoCAD straight to the failing door, corridor, or washroom coordinate.

## Build Instructions (Windows)
```powershell
dotnet build SgArchPilot.AutoCAD.csproj -p:AutoCadApiDir="C:\Program Files\Autodesk\AutoCAD 2025" -f net8.0-windows
```
