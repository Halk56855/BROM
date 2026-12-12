#!/system/bin/sh
# BROM (ext4 / a04): skip setup wizards if they hang on a black screen,
# unless /data/local/tmp/keepwizard exists or persist.debug.keepwizard=1.

[ -f /data/local/tmp/keepwizard ] && exit 0
[ "$(getprop persist.debug.keepwizard)" = "1" ] && exit 0

if [ "$(settings get secure user_setup_complete 2>/dev/null)" != "1" ]; then
  settings put secure user_setup_complete 1 >/dev/null 2>&1
  settings put global device_provisioned 1 >/dev/null 2>&1
  pm disable-user --user 0 com.sec.android.app.SecSetupWizard >/dev/null 2>&1
  pm disable-user --user 0 com.google.android.setupwizard >/dev/null 2>&1
  am force-stop com.sec.android.app.SecSetupWizard >/dev/null 2>&1
  am force-stop com.google.android.setupwizard >/dev/null 2>&1
fi

# Personal Data Intelligence needs usage-access appop
appops set com.samsung.android.smartsuggestions android:get_usage_stats allow >/dev/null 2>&1
