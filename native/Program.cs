// Offline, single-input reader. No paths, commands or plugin names from the caller.
using ACadSharp;
using ACadSharp.Entities;
using ACadSharp.Entities.Tangent;
using ACadSharp.IO;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
try
{
    if (args.Length != 1 || args[0] is not ("native" or "ordinary")) return 2;
    using var ms = new MemoryStream();
    using var input = Console.OpenStandardInput();
    var buf = new byte[65536];
    for (int n; (n = input.Read(buf)) > 0;)
    {
        if (ms.Length + n > 32 * 1024 * 1024) return 2;
        ms.Write(buf, 0, n);
    }
    var sha = Convert.ToHexString(SHA256.HashData(ms.ToArray())).ToLowerInvariant();
    ms.Position = 0;
    int notices = 0, tangentWarnings = 0;
    var cfg = new DwgReaderConfiguration
    {
        KeepUnknownEntities = true, KeepUnknownNonGraphicalObjects = true, Failsafe = false
    };
    var doc = DwgReader.Read(ms, cfg, (s, e) =>
    {
        notices++;
        // Pinned reader can catch a partial decode internally. Treat its diagnostic as a veto.
        if (e.Message?.StartsWith("Tianzheng ", StringComparison.Ordinal) == true)
            tangentWarnings++;
    });
    var records = new List<object>();
    var blocks = new List<object>();
    int chars = 0, seen = 0;
    foreach (var b in doc.BlockRecords)
    {
        if (blocks.Count >= 8192) return 3;
        bool xref = ((int)b.Flags & (4 | 8 | 16 | 32 | 64)) != 0;
        string role = b.Handle == doc.ModelSpace.Handle ? "model" :
            b.Layout != null && b.Name.StartsWith("*Paper_Space", StringComparison.OrdinalIgnoreCase)
            ? "paper" : "definition";
        blocks.Add(new {id = b.Handle.ToString("X"), role, xref});
        foreach (Entity e in b.Entities)
        {
            if (++seen > 500000) return 3;
            var kind = e.ObjectName ?? "UNNAMED";
            object fields = null;
            string child = null;
            bool array = false;
            string layer = e.Layer?.Name ?? "";
            if (e is Insert ins)
            {
                child = ins.Block?.Handle.ToString("X") ?? "";
                array = ins.IsMultiple;
            }
            else if (e is TchText a && kind == "TCH_TEXT")
                fields = Fields(a.Value, a.InsertionPoint.X, a.InsertionPoint.Y, a.InsertionPoint.Z, a.Height, a.Scale);
            else if (e is TchMText m && kind == "TCH_MTEXT")
                fields = Fields(m.Value, m.InsertionPoint.X, m.InsertionPoint.Y, m.InsertionPoint.Z, m.Height, m.Scale);
            else if (e is TextEntity t && kind == "TEXT" && args[0] == "ordinary")
                fields = Fields(t.Value, t.InsertPoint.X, t.InsertPoint.Y, t.InsertPoint.Z, t.Height, 1);
            else if (e is not UnknownEntity && !kind.StartsWith("TCH_", StringComparison.Ordinal)
                     && !kind.Contains("PROXY", StringComparison.OrdinalIgnoreCase)) continue;
            chars += kind.Length + layer.Length;
            if (chars > 2000000 || records.Count >= 50000) return 3;
            records.Add(new {owner = b.Handle.ToString("X"), handle = e.Handle.ToString("X"),
                kind, layer, child, array, fields});
        }
    }
    var declarations = doc.Classes.Where(c => c.IsAnEntity && c.DxfName != null &&
        c.DxfName.StartsWith("TCH_", StringComparison.Ordinal))
        .ToDictionary(c => c.DxfName, c => c.InstanceCount);
    var body = JsonSerializer.SerializeToUtf8Bytes(new {schema = 1, sha, mode = args[0],
        notices, tangentWarnings, declarations, blocks, records});
    if (body.Length > 8 * 1024 * 1024) return 3;
    Console.OpenStandardOutput().Write(body);
    return 0;

    object Fields(string text, double x, double y, double z, double height, double scale)
    {
        if (string.IsNullOrWhiteSpace(text) || text.Length > 4096 ||
            !new[] {x,y,z,height,scale,height*scale}.All(double.IsFinite) ||
            height <= 0 || scale <= 0) return null;
        chars += text.Length;
        return new {text, xyz = new[] {x,y,z}, height, scale};
    }
}
catch (Exception) { return 2; } // no CAD bytes or machine paths in diagnostics
