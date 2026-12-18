package net.creatorconsultant.dwg;

import android.app.Activity;
import android.content.ContentValues;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.os.Environment;
import android.provider.MediaStore;
import android.util.Base64;
import android.webkit.JavascriptInterface;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;

/**
 * Creator Drawing Tools: Schedule to DXF, DWG to DXF + PDF and Drawing Checker in a WebView.
 * The page and the converter engine are served from the app's assets at
 * https://appassets.androidplatform.net/ so ES modules and WebAssembly work.
 * Files are saved to Downloads/Creator Drawing Tools through the AndroidSave bridge.
 */
public class MainActivity extends Activity {
    private static final String HOST = "appassets.androidplatform.net";
    private static final String START = "https://" + HOST + "/index.html";
    private static final int PICK_FILE = 41;

    private WebView web;
    private ValueCallback<Uri[]> pendingPick;
    private final Map<String, Out> outs = new HashMap<>();
    private final Map<String, Out> saved = new HashMap<>();
    private int nextId = 1;

    private static class Out {
        Uri uri;
        OutputStream os;
        String name;
    }

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        web = new WebView(this);
        setContentView(web);

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(true);
        s.setSupportZoom(false);

        web.setWebViewClient(new WebViewClient() {
            @Override
            public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest req) {
                Uri u = req.getUrl();
                if (!HOST.equals(u.getHost())) return null;
                String path = u.getPath();
                if (path == null || path.isEmpty() || path.equals("/")) path = "/index.html";
                String type = mime(path);
                try {
                    InputStream in = getAssets().open("www" + path);
                    String enc = (type.startsWith("text/") || type.endsWith("json")) ? "utf-8" : null;
                    WebResourceResponse resp = new WebResourceResponse(type, enc, in);
                    Map<String, String> h = new HashMap<>();
                    h.put("Cache-Control", "no-cache");
                    resp.setResponseHeaders(h);
                    return resp;
                } catch (IOException e) {
                    return new WebResourceResponse("text/plain", "utf-8", 404, "Not Found",
                            new HashMap<String, String>(), new ByteArrayInputStream(new byte[0]));
                }
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req) {
                Uri u = req.getUrl();
                if (HOST.equals(u.getHost())) return false;
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, u));
                } catch (Exception ignored) {
                }
                return true;
            }
        });

        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (pendingPick != null) pendingPick.onReceiveValue(null);
                pendingPick = callback;
                Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
                i.addCategory(Intent.CATEGORY_OPENABLE);
                i.setType("*/*");
                if (params != null && params.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE) i.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                try {
                    startActivityForResult(i, PICK_FILE);
                } catch (Exception e) {
                    pendingPick = null;
                    callback.onReceiveValue(null);
                    return false;
                }
                return true;
            }
        });

        web.addJavascriptInterface(new Bridge(), "AndroidSave");
        if (state != null) web.restoreState(state);
        else web.loadUrl(START);
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        web.saveState(out);
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        if (request == PICK_FILE && pendingPick != null) {
            Uri[] picked = null;
            if (result == RESULT_OK && data != null) {
                android.content.ClipData cd = data.getClipData();
                if (cd != null && cd.getItemCount() > 0) {
                    picked = new Uri[cd.getItemCount()];
                    for (int k = 0; k < cd.getItemCount(); k++) picked[k] = cd.getItemAt(k).getUri();
                } else if (data.getData() != null) picked = new Uri[]{data.getData()};
            }
            pendingPick.onReceiveValue(picked);
            pendingPick = null;
            return;
        }
        super.onActivityResult(request, result, data);
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (web != null && web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }

    static String mime(String path) {
        String p = path.toLowerCase(Locale.ROOT);
        if (p.endsWith(".html") || p.endsWith(".htm")) return "text/html";
        if (p.endsWith(".js") || p.endsWith(".mjs")) return "text/javascript";
        if (p.endsWith(".css")) return "text/css";
        if (p.endsWith(".json")) return "application/json";
        if (p.endsWith(".wasm")) return "application/wasm";
        if (p.endsWith(".svg")) return "image/svg+xml";
        if (p.endsWith(".png")) return "image/png";
        if (p.endsWith(".pdf")) return "application/pdf";
        if (p.endsWith(".zip")) return "application/zip";
        return "application/octet-stream";
    }

    /** Called from the page: begin(name) -> id, append(id, base64) many times, finish(id) -> saved path,
     *  share("id1,id2", title) -> Android share menu with the saved files. */
    private class Bridge {
        @JavascriptInterface
        public String begin(String name) {
            try {
                ContentValues cv = new ContentValues();
                cv.put(MediaStore.MediaColumns.DISPLAY_NAME, name);
                cv.put(MediaStore.MediaColumns.MIME_TYPE, mime("/" + name));
                cv.put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/Creator Drawing Tools");
                cv.put(MediaStore.MediaColumns.IS_PENDING, 1);
                Uri uri = getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv);
                if (uri == null) return "";
                Out o = new Out();
                o.uri = uri;
                o.name = name;
                o.os = getContentResolver().openOutputStream(uri);
                if (o.os == null) return "";
                synchronized (outs) {
                    String id = String.valueOf(nextId++);
                    outs.put(id, o);
                    return id;
                }
            } catch (Exception e) {
                return "";
            }
        }

        @JavascriptInterface
        public boolean append(String id, String base64) {
            Out o;
            synchronized (outs) {
                o = outs.get(id);
            }
            if (o == null) return false;
            try {
                o.os.write(Base64.decode(base64, Base64.DEFAULT));
                return true;
            } catch (Exception e) {
                return false;
            }
        }

        @JavascriptInterface
        public String finish(String id) {
            Out o;
            synchronized (outs) {
                o = outs.remove(id);
            }
            if (o == null) return "";
            try {
                o.os.close();
                ContentValues cv = new ContentValues();
                cv.put(MediaStore.MediaColumns.IS_PENDING, 0);
                getContentResolver().update(o.uri, cv, null, null);
                synchronized (outs) {
                    saved.put(id, o);
                }
                final String where = "Downloads/Creator Drawing Tools/" + o.name;
                runOnUiThread(() -> Toast.makeText(MainActivity.this, "Saved: " + where, Toast.LENGTH_LONG).show());
                return where;
            } catch (Exception e) {
                return "";
            }
        }

        @JavascriptInterface
        public boolean share(String ids, String title) {
            ArrayList<Uri> uris = new ArrayList<>();
            String type = null;
            synchronized (outs) {
                for (String id : ids.split(",")) {
                    Out o = saved.get(id.trim());
                    if (o == null) continue;
                    uris.add(o.uri);
                    String t = mime("/" + o.name);
                    type = (type == null || type.equals(t)) ? t : "*/*";
                }
            }
            if (uris.isEmpty()) return false;
            final Intent send;
            if (uris.size() == 1) {
                send = new Intent(Intent.ACTION_SEND);
                send.putExtra(Intent.EXTRA_STREAM, uris.get(0));
            } else {
                send = new Intent(Intent.ACTION_SEND_MULTIPLE);
                send.putParcelableArrayListExtra(Intent.EXTRA_STREAM, uris);
            }
            send.setType(type == null ? "*/*" : type);
            send.putExtra(Intent.EXTRA_SUBJECT, title);
            send.putExtra(Intent.EXTRA_TEXT, title + " - Creator Consultant");
            send.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            runOnUiThread(() -> {
                try {
                    startActivity(Intent.createChooser(send, "Share drawing"));
                } catch (Exception e) {
                    Toast.makeText(MainActivity.this, "No app can share this file", Toast.LENGTH_LONG).show();
                }
            });
            return true;
        }
    }
}
