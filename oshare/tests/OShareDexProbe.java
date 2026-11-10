package com.tlsu.oshareairdrop;

import org.luckypray.dexkit.DexKitBridge;
import org.luckypray.dexkit.query.FindMethod;
import org.luckypray.dexkit.query.matchers.MethodMatcher;
import org.luckypray.dexkit.result.MethodData;

import java.util.List;

/** Dumps candidate methods for failed anchors on a foreign OShare build. */
public final class OShareDexProbe {
    public static void main(String[] args) {
        try { run(args); }
        catch (Throwable failure) { failure.printStackTrace(System.err); System.exit(1); }
    }
    private static void run(String[] args) throws Exception {
        System.load(args[0] + "!/lib/arm64-v8a/libdexkit.so");
        try (DexKitBridge dex = DexKitBridge.create(OShareApkFiles.readDexFiles(List.of(args[1])))) {
            // Locate the activity class the same way the resolver does.
            ClassDataProbe.activity(dex);
            ClassDataProbe.service(dex);
        }
    }
    private static final class ClassDataProbe {
        static void activity(DexKitBridge dex) {
            org.luckypray.dexkit.result.ClassData activity = unique(dex, "showPanelSheetDialog", "showDeviceList");
            System.out.println("activity=" + activity.getName());
            dump(activity);
        }
        static void service(DexKitBridge dex) {
            List<MethodData> list = dex.findMethod(FindMethod.create()
                    .matcher(MethodMatcher.create().usingStrings("OShareClient-OShareServiceImpl")));
            System.out.println("serviceImplClass=" + (list.isEmpty() ? "NONE" : list.get(0).getClassName()));
            for (MethodData m : list) System.out.println("  anchor-method=" + m.getName() + " " + m.getParamCount());
        }
        static org.luckypray.dexkit.result.ClassData unique(DexKitBridge dex, String a, String b) {
            List<org.luckypray.dexkit.result.ClassData> classes = dex.findClass(
                    org.luckypray.dexkit.query.FindClass.create()
                            .matcher(org.luckypray.dexkit.query.matchers.ClassMatcher.create()
                                    .usingStrings(a, b)));
            if (classes.size() != 1) throw new IllegalStateException("probe class " + a + ": " + classes.size());
            return classes.get(0);
        }
        static void dump(org.luckypray.dexkit.result.ClassData cls) {
            System.out.println("super=" + (cls.getSuperClass() == null ? "null" : cls.getSuperClass().getName()));
            for (MethodData m : cls.getMethods()) {
                StringBuilder line = new StringBuilder("  " + m.getName() + " " + m.getReturnType() + " (" + m.getParamCount() + ")");
                List<String> strings = m.getUsingStrings();
                if (!strings.isEmpty()) line.append(" strings=").append(strings);
                System.out.println(line);
            }
        }
    }
}
