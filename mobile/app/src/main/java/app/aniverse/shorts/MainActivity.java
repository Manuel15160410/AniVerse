package app.aniverse.shorts;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.DownloadManager;
import android.content.BroadcastReceiver;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import java.util.HashSet;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * Compañera de AniVerse para Windows: abre la página que sirve el PC en la red
 * local y añade lo que un navegador no puede hacer, guardar y compartir vídeos.
 */
public final class MainActivity extends Activity {
    private static final Pattern HOST = Pattern.compile("[A-Za-z0-9.-]{1,253}(?::\\d{1,5})?");

    private SharedPreferences prefs;
    private FrameLayout root;
    private WebView web;
    private String base = "";
    private final Set<Long> toShare = new HashSet<>();

    private final BroadcastReceiver downloads = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            finishDownload(intent.getLongExtra(DownloadManager.EXTRA_DOWNLOAD_ID, -1));
        }
    };

    @Override
    @SuppressLint("UnspecifiedRegisterReceiverFlag") // antes de Android 13 no existe la marca
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("connection", MODE_PRIVATE);
        root = new FrameLayout(this);
        root.setBackgroundColor(getColor(R.color.background));
        // Android 15 dibuja bajo las barras del sistema: se deja su hueco.
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets bars = insets.getInsets(
                        WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
            } else {
                view.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                        insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            }
            return insets;
        });
        setContentView(root);
        IntentFilter filter = new IntentFilter(DownloadManager.ACTION_DOWNLOAD_COMPLETE);
        if (Build.VERSION.SDK_INT >= 33) {
            // Lo emite el gestor de descargas del sistema, que es otra aplicación.
            registerReceiver(downloads, filter, Context.RECEIVER_EXPORTED);
        } else {
            registerReceiver(downloads, filter);
        }
        String host = prefs.getString("host", "");
        if (host.isEmpty()) showSetup(null);
        else open(host, prefs.getString("code", ""));
    }

    @Override
    protected void onDestroy() {
        unregisterReceiver(downloads);
        if (web != null) web.destroy();
        super.onDestroy();
    }

    // ------------------------------------------------------------ conexión

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private TextView label(String text, int size, int color) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextSize(size);
        view.setTextColor(color);
        view.setPadding(0, dp(6), 0, dp(6));
        return view;
    }

    private EditText field(String hint, String value, int type) {
        EditText edit = new EditText(this);
        edit.setHint(hint);
        edit.setText(value);
        edit.setSingleLine(true);
        edit.setInputType(type);
        edit.setMinHeight(dp(52));
        return edit;
    }

    private void showSetup(String error) {
        if (web != null) {
            web.destroy();
            web = null;
        }
        LinearLayout form = new LinearLayout(this);
        form.setOrientation(LinearLayout.VERTICAL);
        form.setGravity(Gravity.CENTER_VERTICAL);
        form.setPadding(dp(24), dp(24), dp(24), dp(24));
        form.addView(label("Conecta con tu PC", 26, 0xFFE8EDF7));
        form.addView(label("En AniVerse para Windows abre Ajustes y activa «Acceso desde el móvil». "
                + "El teléfono y el PC deben estar en la misma Wi‑Fi.", 16, 0xFF97A3BB));
        if (error != null) form.addView(label(error, 16, 0xFFF87171));
        EditText host = field("Dirección (192.168.1.20:8791)", prefs.getString("host", ""),
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        EditText code = field("Código (ABCDE-12345)", prefs.getString("code", ""),
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS
                        | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        form.addView(host);
        form.addView(code);
        Button connect = new Button(this);
        connect.setText("Conectar");
        connect.setMinHeight(dp(52));
        connect.setOnClickListener(view -> {
            String address = host.getText().toString().trim()
                    .replaceFirst("(?i)^http://", "").replaceFirst("/.*$", "");
            if (!HOST.matcher(address).matches()) {
                host.setError("Escribe la dirección que muestra el PC");
                return;
            }
            if (!address.contains(":")) address += ":8791";
            String typed = code.getText().toString().trim();
            prefs.edit().putString("host", address).putString("code", typed).apply();
            open(address, typed);
        });
        form.addView(connect);
        root.removeAllViews();
        root.addView(form);
    }

    private void open(String host, String code) {
        base = "http://" + host;
        if (web != null) web.destroy();
        web = new WebView(this);
        web.setBackgroundColor(getColor(R.color.background));
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMediaPlaybackRequiresUserGesture(false);
        web.addJavascriptInterface(new Bridge(), "AniVerseApp");
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                // El puente solo debe estar al alcance de la página del PC.
                return !request.getUrl().toString().startsWith(base + "/");
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) {
                    view.post(() -> showSetup("No se pudo conectar con " + host
                            + ". Comprueba que AniVerse está abierto en el PC, con el acceso móvil activado."));
                }
            }
        });
        root.removeAllViews();
        root.addView(web);
        web.loadUrl(base + "/m#" + Uri.encode(code));
    }

    // ------------------------------------------------- guardar y compartir

    private void download(String url, String name, boolean share) {
        if (!url.startsWith(base + "/api/shorts/")) return;
        String file = name.replaceAll("[\\\\/:*?\"<>|\\p{Cntrl}]", "").trim();
        if (file.isEmpty() || file.startsWith(".")) file = "short.mp4";
        DownloadManager.Request request = new DownloadManager.Request(Uri.parse(url))
                .setTitle(file)
                .setMimeType("video/mp4")
                .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
                .setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, "AniVerse/" + file);
        long id = getSystemService(DownloadManager.class).enqueue(request);
        if (share) toShare.add(id);
    }

    private void finishDownload(long id) {
        if (!toShare.remove(id)) return;
        DownloadManager manager = getSystemService(DownloadManager.class);
        boolean done = false;
        try (Cursor row = manager.query(new DownloadManager.Query().setFilterById(id))) {
            done = row != null && row.moveToFirst()
                    && row.getInt(row.getColumnIndexOrThrow(DownloadManager.COLUMN_STATUS))
                    == DownloadManager.STATUS_SUCCESSFUL;
        }
        Uri uri = done ? manager.getUriForDownloadedFile(id) : null;
        if (uri == null) {
            Toast.makeText(this, "No se pudo descargar el vídeo", Toast.LENGTH_LONG).show();
            return;
        }
        Intent send = new Intent(Intent.ACTION_SEND)
                .setType("video/mp4")
                .putExtra(Intent.EXTRA_STREAM, uri)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        send.setClipData(ClipData.newRawUri(null, uri));
        startActivity(Intent.createChooser(send, "Compartir Short"));
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (web != null && web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }

    /** Lo que la página del PC puede pedir al teléfono. */
    private final class Bridge {
        @JavascriptInterface
        public void save(String url, String name) {
            runOnUiThread(() -> download(url, name, false));
        }

        @JavascriptInterface
        public void share(String url, String name) {
            runOnUiThread(() -> download(url, name, true));
        }

        @JavascriptInterface
        public void copy(String text) {
            runOnUiThread(() -> getSystemService(ClipboardManager.class)
                    .setPrimaryClip(ClipData.newPlainText("AniVerse", text)));
        }

        @JavascriptInterface
        public void saveCode(String code) {
            prefs.edit().putString("code", code).apply();
        }

        @JavascriptInterface
        public void disconnect() {
            runOnUiThread(() -> {
                prefs.edit().remove("code").apply();
                showSetup(null);
            });
        }
    }
}
