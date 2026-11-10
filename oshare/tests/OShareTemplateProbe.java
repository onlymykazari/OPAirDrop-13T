package com.tlsu.oshareairdrop;

import android.content.Context;
import android.os.Looper;

/**
 * Reads the installed vendor UPKs through production asset code. No hooks, no
 * LSPosed, no app install: only the asset identity/page contracts are exercised.
 */
public final class OShareTemplateProbe {
    private static void check(boolean value, String message) {
        if (!value) throw new AssertionError(message);
    }

    public static void main(String[] args) {
        try { run(); }
        catch (Throwable failure) { failure.printStackTrace(System.err); System.exit(1); }
    }

    private static void run() throws Exception {
        Looper.prepareMainLooper();
        Class<?> thread = Class.forName("android.app.ActivityThread");
        Object system = thread.getMethod("systemMain").invoke(null);
        Context systemContext = (Context) thread.getMethod("getSystemContext").invoke(system);
        Context nativeContext = systemContext.createPackageContext("com.oneplus.oshare",
                Context.CONTEXT_IGNORE_SECURITY);
        check(OShareSendingAssets.prepare(nativeContext), "native sender template rejected: "
                + "installed OShareSending2.0.upk identity no longer matches");
        check(OShareSendingAssets.versionCode() > 0, "sender version missing");
        check(OShareSeedlingAssets.prepare(nativeContext), "native receive template rejected: "
                + OShareSeedlingAssets.status());
        check(OShareSeedlingAssets.versionCode() > 0, "receive version missing");
        check(OShareSeedlingAssets.scopedCancel(), "receive progress action not scoped");
        System.out.println("OSHARE_TEMPLATE_PROBE_PASSED senderVersion=" + OShareSendingAssets.versionCode()
                + " receiveVersion=" + OShareSeedlingAssets.versionCode()
                + " scopedCancel=" + OShareSeedlingAssets.scopedCancel());
        System.exit(0);
    }
}
