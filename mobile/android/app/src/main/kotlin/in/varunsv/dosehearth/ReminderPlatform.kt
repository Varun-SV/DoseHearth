package `in`.varunsv.dosehearth

import android.Manifest
import android.app.Activity
import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodChannel
import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID

internal data class ReminderRecord(
    val occurrenceId: String,
    val scheduledAtMillis: Long,
    val title: String,
    val allowedActions: List<String>,
    val gracePeriodSeconds: Long,
    val reAlertIntervalSeconds: Long,
    val maxReAlerts: Int,
    val reAlertCount: Int,
    val hasBeenShown: Boolean,
) {
    fun toJson(): String = JSONObject()
        .put("occurrenceId", occurrenceId)
        .put("scheduledAtMillis", scheduledAtMillis)
        .put("title", title)
        .put("allowedActions", JSONArray(allowedActions))
        .put("gracePeriodSeconds", gracePeriodSeconds)
        .put("reAlertIntervalSeconds", reAlertIntervalSeconds)
        .put("maxReAlerts", maxReAlerts)
        .put("reAlertCount", reAlertCount)
        .put("hasBeenShown", hasBeenShown)
        .toString()

    companion object {
        fun fromJson(raw: String): ReminderRecord {
            val json = JSONObject(raw)
            val actionsJson = json.optJSONArray("allowedActions") ?: JSONArray()
            val actions = buildList {
                for (index in 0 until actionsJson.length()) {
                    val value = actionsJson.optString(index)
                    if (value.isNotBlank()) add(value)
                }
            }
            return ReminderRecord(
                occurrenceId = json.getString("occurrenceId"),
                scheduledAtMillis = json.getLong("scheduledAtMillis"),
                title = json.getString("title"),
                allowedActions = actions,
                gracePeriodSeconds = json.optLong("gracePeriodSeconds", 0L),
                reAlertIntervalSeconds = json.optLong("reAlertIntervalSeconds", 900L),
                maxReAlerts = json.optInt("maxReAlerts", 2),
                reAlertCount = json.optInt("reAlertCount", 0),
                hasBeenShown = json.optBoolean("hasBeenShown", false),
            )
        }
    }
}

internal class ReminderStore(context: Context) {
    private val secureStore = SecureSqliteStore(context)

    fun put(record: ReminderRecord) {
        secureStore.put(key(record.occurrenceId), record.toJson())
    }

    fun get(occurrenceId: String): ReminderRecord? =
        secureStore.get(key(occurrenceId))?.let(ReminderRecord::fromJson)

    fun list(): List<ReminderRecord> = secureStore.keys(PREFIX).mapNotNull { key ->
        secureStore.get(key)?.let(ReminderRecord::fromJson)
    }

    fun delete(occurrenceId: String) {
        secureStore.delete(key(occurrenceId))
    }

    fun deleteAll() {
        secureStore.deletePrefix(PREFIX)
    }

    private fun key(occurrenceId: String) = "$PREFIX$occurrenceId"

    companion object {
        private const val PREFIX = "reminder/"
    }
}

internal data class ReminderActionRecord(
    val actionId: String = UUID.randomUUID().toString(),
    val occurrenceId: String,
    val action: String,
    val occurredAtMillis: Long = System.currentTimeMillis(),
    val snoozeUntilMillis: Long? = null,
) {
    fun toJson(): String = JSONObject()
        .put("actionId", actionId)
        .put("occurrenceId", occurrenceId)
        .put("action", action)
        .put("occurredAtMillis", occurredAtMillis)
        .put("snoozeUntilMillis", snoozeUntilMillis)
        .toString()

    fun toMap(): Map<String, Any> = buildMap {
        put("actionId", actionId)
        put("occurrenceId", occurrenceId)
        put("action", action)
        put("occurredAtMillis", occurredAtMillis)
        snoozeUntilMillis?.let { put("snoozeUntilMillis", it) }
    }

    companion object {
        fun fromJson(raw: String): ReminderActionRecord {
            val json = JSONObject(raw)
            return ReminderActionRecord(
                actionId = json.getString("actionId"),
                occurrenceId = json.getString("occurrenceId"),
                action = json.getString("action"),
                occurredAtMillis = json.getLong("occurredAtMillis"),
                snoozeUntilMillis = if (json.isNull("snoozeUntilMillis")) {
                    null
                } else {
                    json.getLong("snoozeUntilMillis")
                },
            )
        }
    }
}

internal class ReminderActionStore(context: Context) {
    private val secureStore = SecureSqliteStore(context)

    fun append(record: ReminderActionRecord) {
        secureStore.put("$PREFIX${record.actionId}", record.toJson())
    }

    fun list(): List<ReminderActionRecord> = secureStore.keys(PREFIX).mapNotNull { key ->
        secureStore.get(key)?.let(ReminderActionRecord::fromJson)
    }.sortedBy { it.occurredAtMillis }

    fun delete(actionId: String) {
        secureStore.delete("$PREFIX$actionId")
    }

    fun deleteAll() {
        secureStore.deletePrefix(PREFIX)
    }

    companion object {
        private const val PREFIX = "native-reminder-action/"
    }
}

internal object ReminderScheduler {
    fun exactSchedulingAvailable(context: Context): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return true
        return context.getSystemService(AlarmManager::class.java).canScheduleExactAlarms()
    }

    fun schedule(context: Context, record: ReminderRecord) {
        val manager = context.getSystemService(AlarmManager::class.java)
        val pendingIntent = alarmPendingIntent(context, record.occurrenceId)
        val triggerAt = maxOf(record.scheduledAtMillis, System.currentTimeMillis() + 1_000L)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S && !manager.canScheduleExactAlarms()) {
            manager.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, triggerAt, pendingIntent)
        } else {
            manager.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, triggerAt, pendingIntent)
        }
    }

    fun cancel(context: Context, occurrenceId: String) {
        context.getSystemService(AlarmManager::class.java)
            .cancel(alarmPendingIntent(context, occurrenceId))
    }

    private fun alarmPendingIntent(context: Context, occurrenceId: String): PendingIntent {
        val intent = Intent(context, AlarmReceiver::class.java).apply {
            data = Uri.Builder()
                .scheme("dosehearth")
                .authority("alarm")
                .appendPath(occurrenceId)
                .build()
            putExtra(MainActivity.EXTRA_OCCURRENCE_ID, occurrenceId)
        }
        return PendingIntent.getBroadcast(
            context,
            0,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
    }
}

internal object ReminderNotification {
    private const val CHANNEL_ID = "dose_reminders"

    fun notificationsAuthorized(context: Context): Boolean =
        Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
            context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) ==
            PackageManager.PERMISSION_GRANTED

    fun fullScreenReminderAvailable(context: Context): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.UPSIDE_DOWN_CAKE) return true
        return context.getSystemService(NotificationManager::class.java).canUseFullScreenIntent()
    }

    fun show(context: Context, record: ReminderRecord) {
        if (!notificationsAuthorized(context)) return
        val manager = context.getSystemService(NotificationManager::class.java)
        ensureChannel(manager)

        val builder = notificationBuilder(context)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(record.title)
            .setContentText("Open DoseHearth to resolve this dose.")
            .setCategory(Notification.CATEGORY_ALARM)
            .setVisibility(Notification.VISIBILITY_PRIVATE)
            .setAutoCancel(true)
            .setContentIntent(actionIntent(context, record, "open", fullScreen = false))
            .setDeleteIntent(actionIntent(context, record, "dismissed", fullScreen = false))
            .setPublicVersion(publicNotification(context))

        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) {
            @Suppress("DEPRECATION")
            builder.setPriority(Notification.PRIORITY_MAX)
        }

        if ("taken" in record.allowedActions) {
            builder.addAction(
                Notification.Action.Builder(
                    R.drawable.ic_notification,
                    "Taken",
                    actionIntent(context, record, "taken", fullScreen = false),
                ).build(),
            )
        }
        if ("snoozed" in record.allowedActions) {
            builder.addAction(
                Notification.Action.Builder(
                    R.drawable.ic_notification,
                    "Snooze",
                    actionIntent(context, record, "snoozed", fullScreen = false),
                ).build(),
            )
        }

        if (fullScreenReminderAvailable(context)) {
            builder.setFullScreenIntent(
                actionIntent(context, record, "open", fullScreen = true),
                true,
            )
        }
        manager.notify(record.occurrenceId.hashCode(), builder.build())
    }

    private fun ensureChannel(manager: NotificationManager) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val channel = NotificationChannel(
            CHANNEL_ID,
            "Medication reminders",
            NotificationManager.IMPORTANCE_HIGH,
        ).apply {
            description = "Scheduled DoseHearth medication reminders"
            enableVibration(true)
            lockscreenVisibility = Notification.VISIBILITY_PRIVATE
        }
        manager.createNotificationChannel(channel)
    }

    private fun notificationBuilder(context: Context): Notification.Builder =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(context, CHANNEL_ID)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(context)
        }

    private fun publicNotification(context: Context): Notification = notificationBuilder(context)
        .setSmallIcon(R.drawable.ic_notification)
        .setContentTitle("DoseHearth reminder")
        .setContentText("Open DoseHearth to view the reminder.")
        .build()

    private fun actionIntent(
        context: Context,
        record: ReminderRecord,
        resolution: String,
        fullScreen: Boolean,
    ): PendingIntent {
        val target = if (resolution == "snoozed" || resolution == "dismissed") {
            ReminderActionReceiver::class.java
        } else {
            MainActivity::class.java
        }
        val intent = Intent(context, target).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
            data = Uri.Builder()
                .scheme("dosehearth")
                .authority("reminder-action")
                .appendPath(resolution)
                .appendPath(record.occurrenceId)
                .build()
            putExtra(MainActivity.EXTRA_OCCURRENCE_ID, record.occurrenceId)
            putExtra(MainActivity.EXTRA_RESOLUTION, resolution)
            putExtra(MainActivity.EXTRA_FULL_SCREEN, fullScreen)
        }
        return if (resolution == "snoozed" || resolution == "dismissed") {
            PendingIntent.getBroadcast(
                context,
                0,
                intent,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            )
        } else {
            PendingIntent.getActivity(
                context,
                0,
                intent,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            )
        }
    }
}

class AlarmReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val occurrenceId = intent.getStringExtra(MainActivity.EXTRA_OCCURRENCE_ID) ?: return
        val record = ReminderStore(context).get(occurrenceId) ?: return
        // Nothing is actually displayed once notification authorization has
        // been revoked -- ReminderNotification.show() below already no-ops
        // in that case -- so recording a "shown"/"re_alerted" delivery and
        // consuming a re-alert slot here would desync the server's record
        // of what the household actually saw from what really happened.
        if (!ReminderNotification.notificationsAuthorized(context)) return
        val isReAlert = record.hasBeenShown
        ReminderActionStore(context).append(
            ReminderActionRecord(
                occurrenceId = occurrenceId,
                action = if (isReAlert) "re_alerted" else "shown",
            ),
        )
        ReminderNotification.show(context, record)
        val deliveredReAlerts = record.reAlertCount + if (isReAlert) 1 else 0
        if (deliveredReAlerts < record.maxReAlerts) {
            val next = record.copy(
                scheduledAtMillis = System.currentTimeMillis() +
                    record.reAlertIntervalSeconds * 1_000L,
                reAlertCount = deliveredReAlerts,
                hasBeenShown = true,
            )
            ReminderStore(context).put(next)
            ReminderScheduler.schedule(context, next)
        } else {
            ReminderStore(context).put(
                record.copy(
                    reAlertCount = deliveredReAlerts,
                    hasBeenShown = true,
                ),
            )
        }
    }
}

class ReminderActionReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val occurrenceId = intent.getStringExtra(MainActivity.EXTRA_OCCURRENCE_ID) ?: return
        val recordStore = ReminderStore(context)
        val record = recordStore.get(occurrenceId) ?: return
        val action = intent.getStringExtra(MainActivity.EXTRA_RESOLUTION) ?: return
        val occurredAt = System.currentTimeMillis()
        if (action == "dismissed") {
            ReminderActionStore(context).append(
                ReminderActionRecord(
                    occurrenceId = occurrenceId,
                    action = "dismissed",
                    occurredAtMillis = occurredAt,
                ),
            )
            return
        }
        if (action != "snoozed") return
        val snoozeUntil = occurredAt + DEFAULT_SNOOZE_MILLIS
        ReminderActionStore(context).append(
            ReminderActionRecord(
                occurrenceId = occurrenceId,
                action = "snoozed",
                occurredAtMillis = occurredAt,
                snoozeUntilMillis = snoozeUntil,
            ),
        )
        val snoozed = record.copy(scheduledAtMillis = snoozeUntil)
        recordStore.put(snoozed)
        ReminderScheduler.schedule(context, snoozed)
        context.getSystemService(NotificationManager::class.java)
            .cancel(occurrenceId.hashCode())
    }

    companion object {
        private const val DEFAULT_SNOOZE_MILLIS = 10L * 60L * 1_000L
    }
}

class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val action = intent.action ?: return
        if (
            action != Intent.ACTION_BOOT_COMPLETED &&
                action != AlarmManager.ACTION_SCHEDULE_EXACT_ALARM_PERMISSION_STATE_CHANGED
        ) return

        val pendingResult = goAsync()
        Thread {
            try {
                val now = System.currentTimeMillis()
                ReminderStore(context.applicationContext).list().forEach { record ->
                    if (
                        !record.hasBeenShown ||
                            record.scheduledAtMillis > now ||
                            record.reAlertCount < record.maxReAlerts
                    ) {
                        ReminderScheduler.schedule(context.applicationContext, record)
                    }
                }
            } finally {
                pendingResult.finish()
            }
        }.start()
    }
}

internal class ReminderBridge(
    private val activity: Activity,
    private val requestNotificationPermission: (MethodChannel.Result) -> Unit,
) {
    private val store = ReminderStore(activity)
    private val actionStore = ReminderActionStore(activity)

    fun register(messenger: BinaryMessenger) {
        MethodChannel(messenger, CHANNEL).setMethodCallHandler { call, result ->
            try {
                when (call.method) {
                    "replaceSchedule" -> {
                        val notificationManager =
                            activity.getSystemService(NotificationManager::class.java)
                        store.list().forEach {
                            ReminderScheduler.cancel(activity, it.occurrenceId)
                            notificationManager.cancel(it.occurrenceId.hashCode())
                        }
                        store.deleteAll()
                        parseOccurrences(call.arguments).forEach { record ->
                            store.put(record)
                            ReminderScheduler.schedule(activity, record)
                        }
                        result.success(null)
                    }
                    "cancelOccurrence" -> {
                        val occurrenceId = requiredString(
                            (call.arguments as? Map<*, *>)?.get("occurrenceId") as? String,
                        )
                        ReminderScheduler.cancel(activity, occurrenceId)
                        store.delete(occurrenceId)
                        activity.getSystemService(NotificationManager::class.java)
                            .cancel(occurrenceId.hashCode())
                        result.success(null)
                    }
                    "snoozeOccurrence" -> {
                        val values = call.arguments as? Map<*, *>
                            ?: throw IllegalArgumentException("Missing arguments.")
                        val occurrenceId = requiredString(values["occurrenceId"] as? String)
                        val durationMillis = (values["durationMillis"] as? Number)?.toLong()
                            ?: throw IllegalArgumentException("durationMillis is required.")
                        require(durationMillis > 0) { "durationMillis must be positive." }
                        val existing = store.get(occurrenceId)
                            ?: throw IllegalArgumentException("Unknown occurrence.")
                        val updated = existing.copy(
                            scheduledAtMillis = System.currentTimeMillis() + durationMillis,
                        )
                        store.put(updated)
                        ReminderScheduler.schedule(activity, updated)
                        activity.getSystemService(NotificationManager::class.java)
                            .cancel(occurrenceId.hashCode())
                        result.success(null)
                    }
                    "clearAllReminderState" -> {
                        val notificationManager =
                            activity.getSystemService(NotificationManager::class.java)
                        store.list().forEach {
                            ReminderScheduler.cancel(activity, it.occurrenceId)
                            notificationManager.cancel(it.occurrenceId.hashCode())
                        }
                        store.deleteAll()
                        actionStore.deleteAll()
                        notificationManager.cancelAll()
                        result.success(null)
                    }
                    "exactSchedulingAvailable" -> result.success(
                        ReminderScheduler.exactSchedulingAvailable(activity),
                    )
                    "notificationsAuthorized" -> result.success(
                        ReminderNotification.notificationsAuthorized(activity),
                    )
                    "requestNotificationAuthorization" -> requestNotificationPermission(result)
                    "fullScreenReminderAvailable" -> result.success(
                        ReminderNotification.fullScreenReminderAvailable(activity),
                    )
                    "openPlatformPermissionSettings" -> {
                        openPermissionSettings()
                        result.success(null)
                    }
                    else -> result.notImplemented()
                }
            } catch (error: IllegalArgumentException) {
                result.error("invalid_argument", error.message, null)
            } catch (_: Exception) {
                result.error("reminder_bridge_error", "Reminder platform operation failed.", null)
            }
        }
    }

    private fun parseOccurrences(arguments: Any?): List<ReminderRecord> {
        val root = arguments as? Map<*, *> ?: throw IllegalArgumentException("Missing arguments.")
        val values = root["occurrences"] as? List<*>
            ?: throw IllegalArgumentException("occurrences must be a list.")
        return values.map { raw ->
            val item = raw as? Map<*, *>
                ?: throw IllegalArgumentException("Each occurrence must be a map.")
            val actions = (item["allowedActions"] as? List<*>)
                ?.mapNotNull { it as? String }
                ?: emptyList()
            ReminderRecord(
                occurrenceId = requiredString(item["occurrenceId"] as? String),
                scheduledAtMillis = (item["scheduledAtMillis"] as? Number)?.toLong()
                    ?: throw IllegalArgumentException("scheduledAtMillis is required."),
                title = requiredString(item["title"] as? String),
                allowedActions = actions,
                gracePeriodSeconds = (item["gracePeriodSeconds"] as? Number)?.toLong() ?: 0L,
                reAlertIntervalSeconds =
                    (item["reAlertIntervalSeconds"] as? Number)?.toLong() ?: 900L,
                maxReAlerts = (item["maxReAlerts"] as? Number)?.toInt() ?: 2,
                reAlertCount = (item["reAlertCount"] as? Number)?.toInt() ?: 0,
                hasBeenShown = item["hasBeenShown"] as? Boolean ?: false,
            )
        }
    }

    private fun openPermissionSettings() {
        val intent = if (
            Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
                !ReminderScheduler.exactSchedulingAvailable(activity)
        ) {
            Intent(
                Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM,
                Uri.parse("package:${activity.packageName}"),
            )
        } else {
            Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).apply {
                putExtra(Settings.EXTRA_APP_PACKAGE, activity.packageName)
            }
        }
        activity.startActivity(intent)
    }

    private fun requiredString(value: String?): String {
        require(!value.isNullOrBlank()) { "A non-empty string is required." }
        return value
    }

    companion object {
        private const val CHANNEL = "in.varunsv.dosehearth/reminders"
    }
}
