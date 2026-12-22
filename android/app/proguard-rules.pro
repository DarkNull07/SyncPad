# iroh is called through JNA, which finds classes and methods by name.
-keep class com.sun.jna.** { *; }
-keep class * implements com.sun.jna.** { *; }
-keep class computer.iroh.** { *; }
-dontwarn java.awt.**
# Started by name from the laptop, as Android's shell user (see ShellMain.kt).
-keep class dev.syncpad.app.control.ShellMain { public static void main(java.lang.String[]); }
