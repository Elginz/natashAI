using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using Autodesk.Revit.DB;
using Autodesk.Revit.DB.Architecture;

namespace SgArchPilot.Revit
{
    public sealed record MappedRevitElement(
        string IfcGuid,
        long ElementIdValue,
        string UniqueId,
        long? ParentElementIdValue);

    /// <summary>
    /// Captures export-time IfcGuid -> (ElementId, UniqueId, ParentId) mappings during
    /// plugin-triggered IFC4 / IFC-SG export so split OST_Stairs flights, railings,
    /// and curtain wall sub-elements resolve reliably when clicking compliance findings.
    /// </summary>
    public sealed class IfcGuidMapper
    {
        private readonly ConcurrentDictionary<string, MappedRevitElement> _map =
            new ConcurrentDictionary<string, MappedRevitElement>(StringComparer.Ordinal);

        public int Count => _map.Count;

        public void Clear() => _map.Clear();

        /// <summary>
        /// Snapshot all model elements including child stair runs, landings, and curtain panels.
        /// Call immediately after triggering IFC export on the active Revit document.
        /// </summary>
        public void CaptureDocumentMapping(Document doc)
        {
            _map.Clear();
            var collector = new FilteredElementCollector(doc).WhereElementIsNotElementType();

            foreach (Element elem in collector)
            {
                string? ifcGuid = ReadIfcGuid(elem);
                if (string.IsNullOrWhiteSpace(ifcGuid)) continue;

                long? parentId = ResolveParentId(elem);
                long idVal = GetElementIdLong(elem.Id);

                _map[ifcGuid] = new MappedRevitElement(
                    IfcGuid: ifcGuid,
                    ElementIdValue: idVal,
                    UniqueId: elem.UniqueId,
                    ParentElementIdValue: parentId);
            }
        }

        public bool TryResolve(Document doc, string ifcGuid, out ElementId? elementId)
        {
            elementId = null;

            if (_map.TryGetValue(ifcGuid, out MappedRevitElement? mapped))
            {
                Element? direct = doc.GetElement(mapped.UniqueId);
                if (direct != null)
                {
                    elementId = direct.Id;
                    return true;
                }
                if (mapped.ParentElementIdValue.HasValue)
                {
                    Element? parent = doc.GetElement(MakeElementId(mapped.ParentElementIdValue.Value));
                    if (parent != null)
                    {
                        elementId = parent.Id;
                        return true;
                    }
                }
            }

            // Fallback scan by IFC_GUID parameter if map has not been refreshed yet
            var collector = new FilteredElementCollector(doc).WhereElementIsNotElementType();
            foreach (Element elem in collector)
            {
                if (string.Equals(ReadIfcGuid(elem), ifcGuid, StringComparison.Ordinal))
                {
                    elementId = elem.Id;
                    return true;
                }
            }

            return false;
        }

        private static string? ReadIfcGuid(Element elem)
        {
            Parameter? p = elem.get_Parameter(BuiltInParameter.IFC_GUID);
            string? val = p?.AsString();
            if (!string.IsNullOrWhiteSpace(val)) return val;

            // ExportUtils fallback if available in host Revit version
            try
            {
                return ExportUtils.GetExportId(elem.Document, elem.Id).ToString();
            }
            catch
            {
                return null;
            }
        }

        private static long? ResolveParentId(Element elem)
        {
            // Cover split OST_Stairs child flights and landings
            if (elem is StairsRun run)
            {
                return GetElementIdLong(run.GetStairs().Id);
            }
            if (elem is StairsLanding landing)
            {
                return GetElementIdLong(landing.GetStairs().Id);
            }
            // Cover curtain wall sub-panels / mullions via Host
            if (elem is FamilyInstance fi && fi.Host != null)
            {
                return GetElementIdLong(fi.Host.Id);
            }
            return null;
        }

        private static long GetElementIdLong(ElementId id)
        {
#if REVIT_2025_OR_LATER
            return id.Value;
#else
            return id.IntegerValue;
#endif
        }

        private static ElementId MakeElementId(long value)
        {
#if REVIT_2025_OR_LATER
            return new ElementId(value);
#else
            return new ElementId((int)value);
#endif
        }
    }
}
