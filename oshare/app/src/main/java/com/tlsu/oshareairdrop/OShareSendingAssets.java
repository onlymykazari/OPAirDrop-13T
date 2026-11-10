package com.tlsu.oshareairdrop;

import android.content.Context;
import android.util.Log;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.HashSet;
import java.util.Iterator;
import java.util.Set;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/** Read-only contract for the installed, signed native sender template. */
final class OShareSendingAssets {
    static final String ACTION = "pantanal.intent.business.app.system.OSHARE_SENDER_PROCESS";
    /** Installed system copy; the global OxygenOS build keeps the same page under this package. */
    static final String PACKAGE = "com.oneplus.oshare";
    /**
     * Vendor template identity is the (id, url) pair, not a single id: the global
     * OxygenOS 16 build ships the same OShareSending2.0 page with id 268451948 and
     * url com.oneplus.oshare, while the ColorOS baseline keeps 268451905 with url
     * com.coloros.oshare. Accepting only one constant breaks the other build.
     */
    private static final java.util.Map<String, String> IDENTITIES = java.util.Map.of(
            "268451948", "com.oneplus.oshare",
            "268451905", "com.coloros.oshare");
    private static volatile boolean ready;
    private static long version;
    private static String defaults = "{}";
    static boolean ready() { return ready; }
    static long versionCode() { return version; }
    static JSONObject data() throws Exception { return new JSONObject(defaults); }

    static synchronized boolean prepare(Context context) {
        if (ready) return true;
        try {
            Context nativeContext = PACKAGE.equals(context.getPackageName()) ? context
                    : context.createPackageContext(PACKAGE, Context.CONTEXT_IGNORE_SECURITY);
            byte[] upk;
            try (InputStream input = nativeContext.getAssets().open("OShareSending2.0.upk")) {
                upk = read(input, 16 * 1024 * 1024);
            }
            JSONObject config = null, page = null;
            Set<String> entries = new HashSet<>();
            int expanded = 0;
            try (ZipInputStream input = new ZipInputStream(new java.io.ByteArrayInputStream(upk))) {
                for (ZipEntry entry; (entry = input.getNextEntry()) != null;) {
                    String name = entry.getName();
                    if (!entries.add(name) || name.startsWith("/") || name.contains("../"))
                        throw new IllegalArgumentException("unexpected sender UPK entry");
                    byte[] bytes = read(input, 32 * 1024 * 1024 - expanded);
                    expanded = Math.addExact(expanded, bytes.length);
                    if (name.equals("config.json")) config = new JSONObject(new String(bytes, StandardCharsets.UTF_8));
                    if (name.equals("pages/index.json")) page = new JSONObject(new String(bytes, StandardCharsets.UTF_8));
                }
            }
            if (config == null || page == null) throw new IllegalArgumentException("incomplete sender UPK");
            checkIdentity(config);
            JSONArray actions = config.getJSONObject("intent").getJSONArray("action");
            boolean sending = false;
            for (int i = 0; i < actions.length(); i++) sending |= ACTION.equals(actions.optString(i));
            if (!sending) throw new IllegalArgumentException("sender intent unavailable");
            validatePage(page);
            defaults = page.getJSONObject("data").toString();
            version = config.getJSONObject("identifier").getLong("versionCode");
            ready = true;
            Log.i(Entry.TAG, "Native sender template ready version=" + version);
            return true;
        } catch (Throwable failure) {
            Log.w(Entry.TAG, "Native sender template unavailable; using notification", failure);
            return false;
        }
    }

    /** Template identity must pair the vendor id with the matching host package. */
    static void checkIdentity(JSONObject config) throws Exception {
        JSONObject identifier = config.getJSONObject("identifier");
        String name = identifier.getString("name");
        String id = identifier.getString("id");
        String url = identifier.getString("url");
        if (!"OShareSending2.0".equals(name) || !IDENTITIES.getOrDefault(id, "").equals(url)
                || identifier.getLong("versionCode") <= 0)
            throw new IllegalArgumentException("unrecognized sender UPK identity name=" + name
                    + " id=" + id + " url=" + url);
    }

    static void validatePage(JSONObject page) throws Exception {
        JSONObject action = page.getJSONObject("actions").getJSONObject("btnOnClick");
        JSONObject params = action.getJSONObject("params");
        if (!"message".equals(action.optString("type"))
                || !"com.oplus.oshare.cardwidget".equals(action.optString("uri"))
                || !"cancelTask".equals(params.optString("event"))
                || !"{{instanceId}}".equals(params.optString("instanceId")))
            throw new IllegalArgumentException("sender cancel is not scoped");
        JSONArray template = page.getJSONArray("template");
        if (template.length() == 0 || validateElements(template) == 0)
            throw new IllegalArgumentException("sender layout unavailable");
    }

    private static int validateElements(Object value) throws Exception {
        int controls = 0;
        if (value instanceof JSONObject object) {
            if (object.has("events")) {
                JSONObject events = object.getJSONObject("events");
                String shown = object.optString("shown");
                if (events.length() != 1 || !"btnOnClick".equals(events.optString("click"))
                        || !("{{isShowBtn}}".equals(shown) || "{{isE4Show}}".equals(shown)
                        || "{{isShowProcess}}".equals(shown)))
                    throw new IllegalArgumentException("unknown sender interaction");
                controls++;
            }
            for (Iterator<String> keys = object.keys(); keys.hasNext();) controls += validateElements(object.get(keys.next()));
        } else if (value instanceof JSONArray array) {
            for (int i = 0; i < array.length(); i++) controls += validateElements(array.get(i));
        }
        return controls;
    }

    private static byte[] read(InputStream input, int limit) throws Exception {
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        byte[] buffer = new byte[16384];
        for (int count; (count = input.read(buffer)) != -1;) {
            if (count > limit - output.size()) throw new IllegalArgumentException("sender UPK exceeds size limit");
            output.write(buffer, 0, count);
        }
        return output.toByteArray();
    }
}
