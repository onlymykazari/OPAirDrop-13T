import java.lang.reflect.Method;

/** Discriminates why the Mosey app cannot see the native binder service. */
public final class BinderProbe {
    public static void main(String[] args) throws Exception {
        String name = "com.google.android.moseyservice.IMoseyService/default";
        Class<?> sm = Class.forName("android.os.ServiceManager");
        Object plain = null, declared = null;
        try {
            plain = sm.getMethod("getService", String.class).invoke(null, name);
        } catch (Throwable t) { System.out.println("getService failed: " + t); }
        try {
            declared = sm.getMethod("waitForDeclaredService", String.class).invoke(null, name);
        } catch (Throwable t) { System.out.println("waitForDeclaredService failed: " + t); }
        System.out.println("plain=" + plain);
        System.out.println("declared=" + declared);
        // The app first tries MoseyManager; confirm it is really absent.
        try {
            Class.forName("com.google.android.moseylib.MoseyManager");
            System.out.println("moseylib=present");
        } catch (ClassNotFoundException e) {
            System.out.println("moseylib=absent");
        }
    }
}
