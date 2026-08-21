package `in`.varunsv.dosehearth

import android.Manifest
import android.app.NotificationManager
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.view.WindowManager
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    companion object {
        const val ACTION_CHANNEL = "in.varunsv.dosehearth/reminder_actions"
        const val EXTRA_OCCURRENCE_ID = "dosehearth.occurrence_id"
        const val EXTRA_RESOLUTION = "dosehearth.resolution"
        const val EXTRA_FULL_SCREEN = "dosehearth.full_screen"
        private const val REQUEST_NOTIFICATIONS = 4101
    }

    private var actionChannel: MethodChannel? = null
    private val actionStore by lazy { ReminderActionStore(applicationContext) }
    private var notificationPermissionResult: MethodChannel.Result? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        configureReminderWindow(intent)
    }

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        val messenger = flutterEngine.dartExecutor.binaryMessenger

        SecureStoreBridge(this).register(messenger)
        ReminderBridge(this, ::requestNotificationPermission).register(messenger)

        actionChannel = MethodChannel(messenger, ACTION_CHANNEL).also { channel ->
            channel.setMethodCallHandler { call, result ->
                when (call.method) {
                    "takePendingAction" -> result.success(
                        actionStore.list().firstOrNull()?.toMap(),
                    )
                    "takePendingActions" -> result.success(
                        actionStore.list().map(ReminderActionRecord::toMap),
                    )
                    "acknowledgeAction" -> {
                        val actionId = call.argument<String>("actionId")
                        if (actionId.isNullOrBlank()) {
                            result.error("invalid_argument", "actionId is required.", null)
                        } else {
                            actionStore.delete(actionId)
                            result.success(null)
                        }
                    }
                    else -> result.notImplemented()
                }
            }
        }
        captureReminderAction(intent, notifyDart = false)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        configureReminderWindow(intent)
        captureReminderAction(intent, notifyDart = true)
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray,
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode != REQUEST_NOTIFICATIONS) return

        val result = notificationPermissionResult
        notificationPermissionResult = null
        result?.success(
            grantResults.isNotEmpty() && grantResults[0] == PackageManager.PERMISSION_GRANTED,
        )
    }

    private fun requestNotificationPermission(result: MethodChannel.Result) {
        if (
            Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
                checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) ==
                PackageManager.PERMISSION_GRANTED
        ) {
            result.success(true)
            return
        }
        if (notificationPermissionResult != null) {
            result.error(
                "permission_request_active",
                "A notification permission request is already active.",
                null,
            )
            return
        }
        notificationPermissionResult = result
        requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), REQUEST_NOTIFICATIONS)
    }

    private fun captureReminderAction(intent: Intent?, notifyDart: Boolean) {
        val occurrenceId = intent?.getStringExtra(EXTRA_OCCURRENCE_ID)?.takeIf { it.isNotBlank() }
            ?: return
        val action = intent.getStringExtra(EXTRA_RESOLUTION) ?: "open"
        val record = if (action == "open") {
            null
        } else {
            ReminderActionRecord(occurrenceId = occurrenceId, action = action).also(
                actionStore::append,
            )
        }
        if (action == "taken") {
            ReminderScheduler.cancel(this, occurrenceId)
            ReminderStore(this).delete(occurrenceId)
            getSystemService(NotificationManager::class.java).cancel(occurrenceId.hashCode())
        }
        intent.removeExtra(EXTRA_OCCURRENCE_ID)
        intent.removeExtra(EXTRA_RESOLUTION)
        intent.removeExtra(EXTRA_FULL_SCREEN)
        intent.data = null
        if (notifyDart && record != null) {
            actionChannel?.invokeMethod("onReminderAction", record.toMap())
        }
    }

    private fun configureReminderWindow(intent: Intent?) {
        val fullScreen = intent?.getBooleanExtra(EXTRA_FULL_SCREEN, false) == true
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O_MR1) {
            setShowWhenLocked(fullScreen)
            setTurnScreenOn(fullScreen)
        } else if (fullScreen) {
            @Suppress("DEPRECATION")
            window.addFlags(
                WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED or
                    WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON,
            )
        } else {
            @Suppress("DEPRECATION")
            window.clearFlags(
                WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED or
                    WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON,
            )
        }
    }
}
