# Zero-dependency local HTTP server for the Re:Zero Lost in Memories viewer.
# Uses Windows' built-in .NET TcpListener (no Node.js, no Python, no admin rights).
# Serves pre-built app files from .\dist\ and game assets from .\public\, with
# HTTP Range (206 Partial Content) support for OGG audio and WebM movie seeking.
param(
  [int]$Port = 5180,
  [switch]$NoOpen
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$dist = Join-Path $root 'dist'
$pub  = Join-Path $root 'public'

if (-not (Test-Path (Join-Path $dist 'index.html'))) {
  Write-Host 'Missing viewer\dist\index.html. Run "npm run build" in viewer\ first.' -ForegroundColor Red
  exit 1
}
if (-not (Test-Path (Join-Path $pub 'data\index.json'))) {
  Write-Host 'Missing viewer\public\data\index.json. Copy the full viewer\ folder including public\.' -ForegroundColor Red
  exit 1
}

$code = @'
using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;

public sealed class RezelosServer : IDisposable {
  private readonly string _dist;
  private readonly string _pub;
  private readonly TcpListener _listener;
  private volatile bool _running = true;

  private static readonly Dictionary<string, string> Mime = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase) {
    { ".html", "text/html; charset=utf-8" },
    { ".js",   "application/javascript; charset=utf-8" },
    { ".mjs",  "application/javascript; charset=utf-8" },
    { ".css",  "text/css; charset=utf-8" },
    { ".json", "application/json; charset=utf-8" },
    { ".png",  "image/png" },
    { ".jpg",  "image/jpeg" },
    { ".jpeg", "image/jpeg" },
    { ".webp", "image/webp" },
    { ".svg",  "image/svg+xml" },
    { ".ico",  "image/x-icon" },
    { ".ogg",  "audio/ogg" },
    { ".mp3",  "audio/mpeg" },
    { ".wav",  "audio/wav" },
    { ".webm", "video/webm" },
    { ".mp4",  "video/mp4" },
    { ".fnt",  "text/xml; charset=utf-8" },
    { ".xml",  "text/xml; charset=utf-8" },
    { ".wasm", "application/wasm" },
    { ".moc3", "application/octet-stream" },
  };

  public int Port { get; private set; }

  public RezelosServer(string dist, string pub, int startPort) {
    _dist = Path.GetFullPath(dist);
    _pub  = Path.GetFullPath(pub);
    Exception last = null;
    for (int p = startPort; p < startPort + 20; p++) {
      try {
        var l = new TcpListener(IPAddress.Loopback, p);
        l.Start(128);
        _listener = l;
        Port = p;
        return;
      } catch (Exception ex) { last = ex; }
    }
    throw new Exception("Could not bind any port starting at " + startPort, last);
  }

  public void StartBackground() {
    var t = new Thread(AcceptLoop) { IsBackground = true };
    t.Start();
  }

  private void AcceptLoop() {
    while (_running) {
      try {
        var client = _listener.AcceptTcpClient();
        ThreadPool.QueueUserWorkItem(_ => Handle(client));
      } catch {
        if (!_running) break;
      }
    }
  }

  private string ResolveFile(string urlPath) {
    string rel = urlPath.Split('?')[0];
    try { rel = Uri.UnescapeDataString(rel); } catch { return null; }
    if (rel == "/" || rel == "") rel = "/index.html";
    rel = rel.TrimStart('/').Replace('/', Path.DirectorySeparatorChar);
    if (rel.Contains("..")) return null;
    foreach (var baseDir in new[] { _dist, _pub }) {
      string full = Path.GetFullPath(Path.Combine(baseDir, rel));
      if (!full.StartsWith(baseDir + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)
          && !string.Equals(full, baseDir, StringComparison.OrdinalIgnoreCase)) continue;
      if (File.Exists(full)) return full;
    }
    return null;
  }

  private void Handle(TcpClient client) {
    using (client) {
      client.ReceiveTimeout = 10000;
      client.SendTimeout = 30000;
      try {
        using (var ns = client.GetStream())
        using (var reader = new StreamReader(ns, Encoding.ASCII, false, 4096, true)) {
          string reqLine = reader.ReadLine();
          if (string.IsNullOrEmpty(reqLine)) return;
          var parts = reqLine.Split(' ');
          if (parts.Length < 2) return;
          string method = parts[0], urlPath = parts[1];
          string rangeHeader = null, line;
          while (!string.IsNullOrEmpty(line = reader.ReadLine())) {
            if (line.StartsWith("Range:", StringComparison.OrdinalIgnoreCase))
              rangeHeader = line.Substring(6).Trim();
          }
          if (method != "GET" && method != "HEAD") {
            WriteStatus(ns, "405 Method Not Allowed", 0, "text/plain", null);
            return;
          }
          string file = ResolveFile(urlPath);
          if (file == null) {
            WriteStatus(ns, "404 Not Found", 0, "text/plain", null);
            return;
          }
          string ext = Path.GetExtension(file);
          string ctype;
          if (!Mime.TryGetValue(ext, out ctype)) ctype = "application/octet-stream";
          var fi = new FileInfo(file);
          long total = fi.Length;
          long start = 0, end = total - 1;
          bool partial = false;
          if (!string.IsNullOrEmpty(rangeHeader) && rangeHeader.StartsWith("bytes=")) {
            var spec = rangeHeader.Substring(6).Split(',')[0].Split('-');
            if (spec.Length == 2) {
              long s, e;
              bool hasS = long.TryParse(spec[0], out s);
              bool hasE = long.TryParse(spec[1], out e);
              if (hasS) { start = s; end = hasE ? Math.Min(e, total - 1) : total - 1; }
              else if (hasE) { start = Math.Max(0, total - e); end = total - 1; }
              if (start >= total || start > end) {
                var h416 = Encoding.ASCII.GetBytes(
                  "HTTP/1.1 416 Range Not Satisfiable\r\nContent-Range: bytes */" + total +
                  "\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                ns.Write(h416, 0, h416.Length);
                return;
              }
              partial = true;
            }
          }
          long len = total == 0 ? 0 : (end - start + 1);
          string extra = partial ? ("Content-Range: bytes " + start + "-" + end + "/" + total + "\r\n") : null;
          WriteStatus(ns, partial ? "206 Partial Content" : "200 OK", len, ctype, extra);
          if (method == "HEAD" || len == 0) return;
          using (var fs = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.ReadWrite, 65536)) {
            if (start > 0) fs.Seek(start, SeekOrigin.Begin);
            var buf = new byte[65536];
            long left = len;
            while (left > 0) {
              int n = fs.Read(buf, 0, (int)Math.Min(buf.Length, left));
              if (n <= 0) break;
              ns.Write(buf, 0, n);
              left -= n;
            }
          }
        }
      } catch { }
    }
  }

  private static void WriteStatus(NetworkStream ns, string status, long len, string ctype, string extra) {
    var sb = new StringBuilder();
    sb.Append("HTTP/1.1 ").Append(status).Append("\r\n");
    sb.Append("Content-Type: ").Append(ctype).Append("\r\n");
    sb.Append("Content-Length: ").Append(len).Append("\r\n");
    sb.Append("Accept-Ranges: bytes\r\n");
    sb.Append("Cache-Control: no-cache\r\n");
    if (extra != null) sb.Append(extra);
    sb.Append("Connection: close\r\n\r\n");
    var bytes = Encoding.ASCII.GetBytes(sb.ToString());
    ns.Write(bytes, 0, bytes.Length);
  }

  public void Dispose() {
    _running = false;
    try { _listener.Stop(); } catch { }
  }
}
'@

if (-not ('RezelosServer' -as [type])) {
  Add-Type -TypeDefinition $code -Language CSharp
}

$server = New-Object RezelosServer($dist, $pub, $Port)
$server.StartBackground()
$url = "http://127.0.0.1:$($server.Port)/"

Write-Host "Re:Zero Lost in Memories running at $url" -ForegroundColor Cyan
Write-Host "Keep this window open while playing. Press Ctrl+C or close this window to stop."
Write-Host ""

if (-not $NoOpen) {
  $chrome = @(
    "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
    "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
    "$env:LocalAppData\Google\Chrome\Application\chrome.exe"
  ) | Where-Object { Test-Path $_ } | Select-Object -First 1
  if ($chrome) {
    Start-Process -FilePath $chrome -ArgumentList $url
  } else {
    Start-Process $url
  }
}

try {
  while ($true) { Start-Sleep -Seconds 1 }
} finally {
  $server.Dispose()
}
