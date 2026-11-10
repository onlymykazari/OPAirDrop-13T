package com.tlsu.oshareairdrop;

import java.util.zip.ZipFile;
import java.nio.charset.StandardCharsets;
import org.json.JSONObject;

/** Validates the real native confirmation pages/identity and refuses unsafe layouts. */
public final class OShareSeedlingAssetsTest {
    interface Mutation { void apply(JSONObject value) throws Exception; }
    static JSONObject config;
    static JSONObject page;
    static JSONObject rejectPage;

    static void rejectsIdentity(String name, Mutation mutation) throws Exception {
        JSONObject changed = new JSONObject(config.toString());
        mutation.apply(changed);
        try { OShareSeedlingAssets.checkIdentity(changed); }
        catch (IllegalArgumentException expected) { return; }
        throw new AssertionError(name + " accepted");
    }

    static void confirmsIdentity(String name, String id, String url) throws Exception {
        JSONObject changed = new JSONObject(config.toString());
        JSONObject identifier = changed.getJSONObject("identifier");
        identifier.put("id", id);
        identifier.put("url", url);
        OShareSeedlingAssets.checkIdentity(changed);
    }

    static void rejectsPage(String name, Mutation mutation) throws Exception {
        JSONObject changed = new JSONObject(rejectPage.toString());
        mutation.apply(changed);
        // Any refusal keeps the native template disabled; production catches Throwable.
        try { OShareSeedlingAssets.validateTemplate(changed); }
        catch (RuntimeException expected) { return; }
        throw new AssertionError(name + " accepted");
    }

    private static Object findInteractive(Object value) {
        if (value instanceof JSONObject object) {
            if (object.has("events")) return object;
            for (java.util.Iterator<String> keys = object.keys(); keys.hasNext();) {
                Object found = findInteractive(object.get(keys.next()));
                if (found != null) return found;
            }
        } else if (value instanceof org.json.JSONArray array) {
            for (int i = 0; i < array.length(); i++) {
                Object found = findInteractive(array.get(i));
                if (found != null) return found;
            }
        }
        return null;
    }

    public static void main(String[] args) throws Exception {
        try (ZipFile zip = new ZipFile(args[0])) {
            config = new JSONObject(new String(zip.getInputStream(zip.getEntry("config.json"))
                    .readAllBytes(), StandardCharsets.UTF_8));
            page = new JSONObject(new String(zip.getInputStream(zip.getEntry("pages/index.json"))
                    .readAllBytes(), StandardCharsets.UTF_8));
            rejectPage = new JSONObject(new String(zip.getInputStream(zip.getEntry("pages/index2.json"))
                    .readAllBytes(), StandardCharsets.UTF_8));
        }
        OShareSeedlingAssets.checkIdentity(config);
        JSONObject identifier = config.getJSONObject("identifier");
        System.out.println("seedling identity id=" + identifier.getString("id")
                + " url=" + identifier.getString("url") + " versionCode=" + identifier.getLong("versionCode"));
        confirmsIdentity("global pair", "268451947", "com.oneplus.oshare");
        confirmsIdentity("ColorOS pair", "268451904", "com.coloros.oshare");
        rejectsIdentity("cross-ROM pair", c -> {
            c.getJSONObject("identifier").put("id", "268451947");
            c.getJSONObject("identifier").put("url", "com.coloros.oshare");
        });
        rejectsIdentity("unknown id", c -> c.getJSONObject("identifier").put("id", "268451999"));
        rejectsIdentity("wrong name", c -> c.getJSONObject("identifier").put("name", "OShareConfirm3.0"));
        rejectsIdentity("missing version", c -> c.getJSONObject("identifier").put("versionCode", 0));
        int[] counts = OShareSeedlingAssets.validateTemplate(page);
        System.out.println("confirm index accepted accept=" + counts[0] + " decline=" + counts[1]
                + " cancel=" + counts[2]);
        OShareSeedlingAssets.validateTemplate(rejectPage);
        // An interactive element our controls cannot hide must fail closed.
        rejectsPage("uncontrolled shown", p -> ((JSONObject) findInteractive(p)).put("shown", true));
        rejectsPage("unknown event", p -> ((JSONObject) findInteractive(p))
                .put("events", new JSONObject().put("click", "longClick")));
        rejectsPage("foreign target", p -> {
            JSONObject action = p.getJSONObject("actions")
                    .getJSONObject(((JSONObject) findInteractive(p)).getJSONObject("events").getString("click"));
            action.put("uri", "other.provider");
        });
        rejectsPage("empty layout", p -> p.put("template", new org.json.JSONArray()));
        System.out.println("OShareSeedlingAssets: id/url identity pairs, both native pages and"
                + " 4 unsafe layout mutations checked");
    }
}
