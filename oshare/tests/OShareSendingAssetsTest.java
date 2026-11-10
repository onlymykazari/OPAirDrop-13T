package com.tlsu.oshareairdrop;

import java.util.zip.ZipFile;
import java.nio.charset.StandardCharsets;
import org.json.JSONObject;

/** Validates the real native page/identity and refuses altered or unscoped actions. */
public final class OShareSendingAssetsTest {
    interface Mutation { void apply(JSONObject config) throws Exception; }
    static JSONObject config;
    static JSONObject page;
    static void rejectsIdentity(String name, Mutation mutation) throws Exception {
        JSONObject changed = new JSONObject(config.toString());
        mutation.apply(changed);
        try { OShareSendingAssets.checkIdentity(changed); }
        catch (IllegalArgumentException expected) { return; }
        throw new AssertionError(name + " accepted");
    }
    static void confirmsIdentity(String name, String id, String url) throws Exception {
        JSONObject changed = new JSONObject(config.toString());
        JSONObject identifier = changed.getJSONObject("identifier");
        identifier.put("id", id);
        identifier.put("url", url);
        OShareSendingAssets.checkIdentity(changed);
    }
    static void rejects(String name, Mutation mutation) throws Exception {
        JSONObject changed = new JSONObject(page.toString());
        mutation.apply(changed);
        try { OShareSendingAssets.validatePage(changed); }
        catch (IllegalArgumentException expected) { return; }
        throw new AssertionError(name + " accepted");
    }
    public static void main(String[] args) throws Exception {
        try (ZipFile zip = new ZipFile(args[0])) {
            config = new JSONObject(new String(zip.getInputStream(zip.getEntry("config.json"))
                    .readAllBytes(), StandardCharsets.UTF_8));
            page = new JSONObject(new String(zip.getInputStream(zip.getEntry("pages/index.json"))
                    .readAllBytes(), StandardCharsets.UTF_8));
        }
        OShareSendingAssets.checkIdentity(config);
        JSONObject identifier = config.getJSONObject("identifier");
        System.out.println("sender identity id=" + identifier.getString("id")
                + " url=" + identifier.getString("url") + " versionCode=" + identifier.getLong("versionCode"));
        // Both ROM builds ship the same page under different (id, url) pairs; the pair,
        // not one hardcoded id, is the identity. A mismatched pair stays rejected.
        confirmsIdentity("global pair", "268451948", "com.oneplus.oshare");
        confirmsIdentity("ColorOS pair", "268451905", "com.coloros.oshare");
        rejectsIdentity("cross-ROM pair", c -> {
            c.getJSONObject("identifier").put("id", "268451948");
            c.getJSONObject("identifier").put("url", "com.coloros.oshare");
        });
        rejectsIdentity("unknown id", c -> c.getJSONObject("identifier").put("id", "268451999"));
        rejectsIdentity("wrong name", c -> c.getJSONObject("identifier").put("name", "OShareSending3.0"));
        rejectsIdentity("missing version", c -> c.getJSONObject("identifier").put("versionCode", 0));
        OShareSendingAssets.validatePage(page);
        rejects("unscoped cancel", p -> p.getJSONObject("actions").getJSONObject("btnOnClick").getJSONObject("params").remove("instanceId"));
        rejects("native target", p -> p.getJSONObject("actions").getJSONObject("btnOnClick").put("uri", "other.provider"));
        rejects("unknown action", p -> p.getJSONObject("actions").getJSONObject("btnOnClick").getJSONObject("params").put("event", "cancelAll"));
        rejects("uncontrolled button", p -> p.getJSONArray("template").put(new JSONObject()
                .put("events", new JSONObject().put("click", "btnOnClick")).put("shown", true)));
        rejects("unknown event", p -> p.getJSONArray("template").put(new JSONObject()
                .put("events", new JSONObject().put("longClick", "btnOnClick")).put("shown", "{{isShowBtn}}")));
        rejects("empty layout", p -> p.put("template", new org.json.JSONArray()));
        System.out.println("OShareSendingAssets: id/url identity pairs and original signed-template"
                + " contract with 6 unsafe page mutations checked");
    }
}
