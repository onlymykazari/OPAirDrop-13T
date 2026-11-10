import java.io.FileOutputStream;
import java.io.FileDescriptor;
import java.lang.reflect.Method;

public final class MoseyDumpProbe {
    static Object binder;
    static Method transact;

    static Object service() throws Exception {
        if (binder != null) return binder;
        Class<?> sm = Class.forName("android.os.ServiceManager");
        String name = "com.google.android.moseyservice.IMoseyService/default";
        try {
            binder = sm.getMethod("waitForDeclaredService", String.class).invoke(null, name);
        } catch (Throwable t) { System.out.println("waitForDeclaredService failed: " + t); }
        if (binder == null) binder = sm.getMethod("getService", String.class).invoke(null, name);
        transact = Class.forName("android.os.IBinder").getMethod("transact",
                int.class, Class.forName("android.os.Parcel"), Class.forName("android.os.Parcel"), int.class);
        return binder;
    }

    static android.os.Parcel newParcel() throws Exception {
        return (android.os.Parcel) Class.forName("android.os.Parcel").getMethod("obtain").invoke(null);
    }

    static void writeToken(Object p) throws Exception {
        p.getClass().getMethod("writeInterfaceToken", String.class)
                .invoke(p, "com.google.android.moseyservice.IMoseyService");
    }

    public static void main(String[] args) throws Exception {
        Object b = service();
        System.out.println("binder=" + b);
        if (b == null) return;
        // transaction 4: queryMoseyHardwareCapability
        Object in = newParcel(), out = newParcel();
        writeToken(in);
        boolean ok = (Boolean) transact.invoke(b, 4, in, out, 0);
        out.getClass().getMethod("readException").invoke(out);
        byte[] cap = (byte[]) out.getClass().getMethod("createByteArray").invoke(out);
        System.out.println("transact4=" + ok + " capability=" + hex(cap));
        // dump
        try {
            Class<?> iface = Class.forName("android.os.IBinder");
            Method dump;
            try {
                dump = iface.getMethod("dump", FileDescriptor.class, String[].class);
            } catch (NoSuchMethodException e) {
                dump = b.getClass().getMethod("dump", FileDescriptor.class, String[].class);
            }
            FileOutputStream fos = new FileOutputStream("/data/local/tmp/mosey-dump.txt");
            dump.invoke(b, fos.getFD(), new String[]{"-a"});
            fos.close();
            System.out.println("dump written");
        } catch (Throwable t) {
            System.out.println("dump failed: " + t);
        }
    }

    static String hex(byte[] d) {
        if (d == null) return "null";
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < d.length && i < 64; i++) sb.append(String.format("%02x", d[i]));
        return sb.toString();
    }
}
