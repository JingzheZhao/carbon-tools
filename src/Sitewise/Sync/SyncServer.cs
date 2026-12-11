using System;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Text;
using System.Threading;

namespace Sitewise.Sync
{
    /// <summary>
    /// Minimal local HTTP server embedded in the CC Sync component
    /// (docs/decision-record.md section 16: a local server inside the component,
/// rather than Speckle).
    /// Serves the current sync JSON at /data.json, the catalogue under /data/,
    /// and the viewer at /.
    /// The transport can later be swapped for WebSocket without touching the protocol.
    /// </summary>
    public class SyncServer : IDisposable
    {
        private HttpListener _listener;
        private Thread _thread;
        private volatile string _json = "{}";
        private volatile string _statusLine = "0 objects";

        private static readonly string _viewerHtml = LoadResource("WebAssets.viewer.html");
        private static readonly string _catalogue  = LoadResource("Data.catalogue.json");

        /// <summary>
        /// Preferred port. Browser local storage is scoped to origin, which includes
        /// the port, so a port that changed on every start silently orphaned anything
        /// the viewer had saved. Keeping it stable is what makes saved schemes survive
        /// a Rhino restart.
        /// </summary>
        private const int PreferredPort = 51275;

        public int Port { get; private set; } = -1;

        public bool IsRunning => _listener != null && _listener.IsListening;

        public void Start()
        {
            if (IsRunning)
            {
                return;
            }

            Port = ResolvePort();
            _listener = new HttpListener();
            _listener.Prefixes.Add($"http://localhost:{Port}/");
            _listener.Start();

            _thread = new Thread(Listen) { IsBackground = true };
            _thread.Start();
        }

        public void Stop()
        {
            if (_listener == null)
            {
                return;
            }

            try
            {
                _listener.Stop();
                _listener.Close();
            }
            catch (ObjectDisposedException)
            {
            }

            _listener = null;
            Port = -1;
        }

        public void UpdateData(string json, string statusLine)
        {
            _json = json;
            _statusLine = statusLine;
        }

        private void Listen()
        {
            var listener = _listener;
            while (listener != null && listener.IsListening)
            {
                HttpListenerContext context;
                try
                {
                    context = listener.GetContext();
                }
                catch (Exception)
                {
                    break;
                }

                try
                {
                    HandleRequest(context);
                }
                catch (Exception)
                {
                    // Ignore malformed requests, keep serving.
                }
            }
        }

        private void HandleRequest(HttpListenerContext context)
        {
            var path = context.Request.Url.AbsolutePath;

            if (path.StartsWith("/project/"))
            {
                HandleProject(context, path);
            }
            else if (path == "/data.json")
            {
                // the live sync payload from Rhino, not the carbon dataset
                WriteResponse(context, "application/json", _json);
            }
            else if (path == "/data/catalogue.js")
            {
                // Names, categories and construction layers. No carbon figure
                // is in here and none is served from this process: those are
                // covered by the agreement with Sasaki and stay on the
                // calculation service, which this also tells the viewer where
                // to find. A plain script tag keeps the viewer's start-up order
                // synchronous, so the picker is filled before it first draws.
                WriteResponse(context, "application/javascript",
                    "const CAT=" + Catalogue() + ";\n" +
                    "window.SITEWISE_CALC=" + JsonString(CalcService()) + ";");
            }
            else if (path == "/data/catalogue.json")
            {
                WriteResponse(context, "application/json", Catalogue());
            }
            else
            {
                WriteResponse(context, "text/html", DevViewerHtml() ?? _viewerHtml);
            }
        }

        /// <summary>
        /// The project routes. Everything the page asks for happens inside the
        /// folder the user picked in a native dialog; the browser never names a
        /// path, so it cannot reach anywhere it was not sent.
        /// </summary>
        private void HandleProject(HttpListenerContext context, string path)
        {
            Newtonsoft.Json.Linq.JObject result;

            switch (path)
            {
                case "/project/new":
                    result = ProjectStore.Create();
                    break;

                case "/project/open":
                    result = ProjectStore.Open();
                    break;

                case "/project/open-recent":
                    result = ProjectStore.OpenRecent((string)ReadBody(context)?["path"]);
                    break;

                case "/project/save":
                    result = ProjectStore.Save(ReadBody(context));
                    break;

                case "/project/recent":
                    result = new Newtonsoft.Json.Linq.JObject
                    {
                        ["ok"] = true,
                        ["recent"] = ProjectStore.Recent()
                    };
                    break;

                default:
                    result = new Newtonsoft.Json.Linq.JObject
                    {
                        ["ok"] = false,
                        ["error"] = "Unknown project route."
                    };
                    break;
            }

            WriteResponse(context, "application/json",
                          result.ToString(Newtonsoft.Json.Formatting.None));
        }

        private static Newtonsoft.Json.Linq.JObject ReadBody(HttpListenerContext context)
        {
            try
            {
                using (var reader = new StreamReader(context.Request.InputStream,
                                                     context.Request.ContentEncoding ?? Encoding.UTF8))
                {
                    string text = reader.ReadToEnd();
                    return string.IsNullOrWhiteSpace(text)
                        ? new Newtonsoft.Json.Linq.JObject()
                        : Newtonsoft.Json.Linq.JObject.Parse(text);
                }
            }
            catch (Exception)
            {
                return new Newtonsoft.Json.Linq.JObject();
            }
        }

        /// <summary>
        /// Development override. If CARBONTOOLS_VIEWER points at a viewer.html on disk,
        /// serve that file and re-read it on every request, so front-end changes only
        /// need a browser refresh instead of rebuilding the .gha and restarting Rhino.
        /// Returns null in normal use, and the embedded resource is used instead.
        /// </summary>
        private static string DevViewerHtml()
        {
            return DevFile(Environment.GetEnvironmentVariable("CARBONTOOLS_VIEWER"));
        }

        private static string Catalogue()
        {
            return DevData("catalogue.json") ?? _catalogue;
        }

        /// <summary>
        /// Where the viewer sends its quantities. SITEWISE_CALC points it at a
        /// service being worked on locally; otherwise it is the hosted one.
        /// </summary>
        private static string CalcService()
        {
            var url = Environment.GetEnvironmentVariable("SITEWISE_CALC");
            return string.IsNullOrWhiteSpace(url) ? DefaultCalcService : url.Trim();
        }

        private const string DefaultCalcService = "http://localhost:8787";

        /// <summary>
        /// A JSON string literal, so a URL carrying a quote cannot end the
        /// statement it is being written into.
        /// </summary>
        private static string JsonString(string value)
        {
            var sb = new System.Text.StringBuilder("\"");
            foreach (var c in value ?? string.Empty)
            {
                if (c == '"' || c == '\\') sb.Append('\\').Append(c);
                else if (c < ' ') sb.Append("\\u").Append(((int)c).ToString("x4"));
                else sb.Append(c);
            }
            return sb.Append('"').ToString();
        }

        /// <summary>
        /// Development override for the catalogue, mirroring CARBONTOOLS_VIEWER.
        /// Point CARBONTOOLS_DATA at the folder holding catalogue.json to edit
        /// it and see the result on a browser refresh.
        /// </summary>
        private static string DevData(string fileName)
        {
            var dir = Environment.GetEnvironmentVariable("CARBONTOOLS_DATA");
            return string.IsNullOrWhiteSpace(dir)
                ? null
                : DevFile(Path.Combine(dir, fileName));
        }

        private static string DevFile(string path)
        {
            try
            {
                if (string.IsNullOrWhiteSpace(path) || !File.Exists(path))
                {
                    return null;
                }

                return File.ReadAllText(path, Encoding.UTF8);
            }
            catch
            {
                // never let a bad dev path break the server
                return null;
            }
        }

        private static string LoadResource(string suffix)
        {
            var assembly = Assembly.GetExecutingAssembly();
            var resourceName = "Sitewise." + suffix;

            using (var stream = assembly.GetManifestResourceStream(resourceName))
            {
                if (stream == null)
                {
                    // a missing resource is a packaging fault, not a runtime one;
                    // say so in a form the caller can render
                    return suffix.EndsWith(".json")
                        ? "{}"
                        : "<html><body>Embedded resource " + suffix + " not found.</body></html>";
                }

                using (var reader = new StreamReader(stream, Encoding.UTF8))
                {
                    return reader.ReadToEnd();
                }
            }
        }

        private static void WriteResponse(HttpListenerContext context, string contentType, string body)
        {
            var buffer = Encoding.UTF8.GetBytes(body);
            context.Response.ContentType = contentType;
            context.Response.ContentEncoding = Encoding.UTF8;
            context.Response.ContentLength64 = buffer.Length;
            context.Response.OutputStream.Write(buffer, 0, buffer.Length);
            context.Response.OutputStream.Close();
        }

        /// <summary>
        /// Use the same port every time so the viewer's saved state is still there
        /// tomorrow, but never fail to start because something else holds it.
        /// </summary>
        private static int ResolvePort()
        {
            if (IsPortFree(PreferredPort))
            {
                return PreferredPort;
            }

            return FindFreePort();
        }

        private static bool IsPortFree(int port)
        {
            TcpListener probe = null;
            try
            {
                probe = new TcpListener(IPAddress.Loopback, port);
                probe.Start();
                return true;
            }
            catch (SocketException)
            {
                return false;
            }
            finally
            {
                if (probe != null)
                {
                    try { probe.Stop(); } catch { }
                }
            }
        }

        private static int FindFreePort()
        {
            var tcpListener = new TcpListener(IPAddress.Loopback, 0);
            tcpListener.Start();
            int port = ((IPEndPoint)tcpListener.LocalEndpoint).Port;
            tcpListener.Stop();
            return port;
        }

        public void Dispose()
        {
            Stop();
        }
    }
}
