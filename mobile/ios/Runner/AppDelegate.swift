import CryptoKit
import Flutter
import Security
import UIKit
import UserNotifications

private final class SecureFileStore {
  private let service = "in.varunsv.dosehearth.secure"
  private let account = "local-aes-v1"
  private let directory: URL
  private let lock = NSLock()

  init() {
    let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
    directory = base.appendingPathComponent("DoseHearthSecure", isDirectory: true)
    try? FileManager.default.createDirectory(
      at: directory,
      withIntermediateDirectories: true,
      attributes: [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication]
    )
    var values = URLResourceValues()
    values.isExcludedFromBackup = true
    var protectedDirectory = directory
    try? protectedDirectory.setResourceValues(values)
  }

  func put(_ key: String, _ value: String) throws {
    lock.lock()
    defer { lock.unlock() }
    try writeUnlocked(key, value)
  }

  func putIfAbsent(_ key: String, _ value: String) throws -> Bool {
    lock.lock()
    defer { lock.unlock() }
    let target = file(key)
    if FileManager.default.fileExists(atPath: target.path) { return false }
    try writeUnlocked(key, value)
    return true
  }

  func get(_ key: String) throws -> String? {
    lock.lock()
    defer { lock.unlock() }
    let target = file(key)
    guard FileManager.default.fileExists(atPath: target.path) else { return nil }
    let combined = try Data(contentsOf: target)
    let box = try AES.GCM.SealedBox(combined: combined)
    let clear = try AES.GCM.open(box, using: try encryptionKey())
    let object = try JSONSerialization.jsonObject(with: clear) as? [String: String]
    guard object?["key"] == key else { throw StoreError.invalidRecord }
    return object?["value"]
  }

  func delete(_ key: String) throws {
    lock.lock()
    defer { lock.unlock() }
    let target = file(key)
    if FileManager.default.fileExists(atPath: target.path) {
      try FileManager.default.removeItem(at: target)
    }
  }

  func keys(prefix: String) throws -> [String] {
    lock.lock()
    defer { lock.unlock() }
    let urls = try FileManager.default.contentsOfDirectory(
      at: directory,
      includingPropertiesForKeys: nil
    )
    var found: [String] = []
    for url in urls where url.pathExtension == "sealed" {
      do {
        let combined = try Data(contentsOf: url)
        let box = try AES.GCM.SealedBox(combined: combined)
        let clear = try AES.GCM.open(box, using: try encryptionKey())
        if let object = try JSONSerialization.jsonObject(with: clear) as? [String: String],
           let key = object["key"], key.hasPrefix(prefix) {
          found.append(key)
        }
      } catch {
        throw StoreError.invalidRecord
      }
    }
    return found.sorted()
  }

  private func writeUnlocked(_ key: String, _ value: String) throws {
    let clear = try JSONSerialization.data(withJSONObject: ["key": key, "value": value])
    guard let combined = try AES.GCM.seal(clear, using: try encryptionKey()).combined else {
      throw StoreError.invalidRecord
    }
    try combined.write(to: file(key), options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
  }

  private func file(_ key: String) -> URL {
    let digest = SHA256.hash(data: Data(key.utf8)).map { String(format: "%02x", $0) }.joined()
    return directory.appendingPathComponent(digest).appendingPathExtension("sealed")
  }

  private func encryptionKey() throws -> SymmetricKey {
    let query: [String: Any] = [
      kSecClass as String: kSecClassGenericPassword,
      kSecAttrService as String: service,
      kSecAttrAccount as String: account,
      kSecReturnData as String: true,
      kSecMatchLimit as String: kSecMatchLimitOne,
    ]
    var result: CFTypeRef?
    let status = SecItemCopyMatching(query as CFDictionary, &result)
    if status == errSecSuccess, let data = result as? Data {
      return SymmetricKey(data: data)
    }
    guard status == errSecItemNotFound else { throw StoreError.keychain(status) }
    var bytes = Data(count: 32)
    let randomStatus = bytes.withUnsafeMutableBytes {
      SecRandomCopyBytes(kSecRandomDefault, 32, $0.baseAddress!)
    }
    guard randomStatus == errSecSuccess else { throw StoreError.keychain(randomStatus) }
    let add: [String: Any] = [
      kSecClass as String: kSecClassGenericPassword,
      kSecAttrService as String: service,
      kSecAttrAccount as String: account,
      kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
      kSecValueData as String: bytes,
    ]
    let addStatus = SecItemAdd(add as CFDictionary, nil)
    guard addStatus == errSecSuccess else { throw StoreError.keychain(addStatus) }
    return SymmetricKey(data: bytes)
  }

  private enum StoreError: Error {
    case invalidRecord
    case keychain(OSStatus)
  }
}

private struct NativeReminderAction {
  let actionId: String
  let occurrenceId: String
  let action: String
  let occurredAtMillis: Int64
  let snoozeUntilMillis: Int64?

  init(
    actionId: String = UUID().uuidString.lowercased(),
    occurrenceId: String,
    action: String,
    occurredAtMillis: Int64? = nil,
    snoozeUntilMillis: Int64? = nil
  ) {
    self.actionId = actionId
    self.occurrenceId = occurrenceId
    self.action = action
    self.occurredAtMillis = occurredAtMillis ?? Int64(Date().timeIntervalSince1970 * 1000)
    self.snoozeUntilMillis = snoozeUntilMillis
  }

  init(json: [String: Any]) throws {
    guard let actionId = json["actionId"] as? String,
          let occurrenceId = json["occurrenceId"] as? String,
          let action = json["action"] as? String,
          let occurredAtMillis = (json["occurredAtMillis"] as? NSNumber)?.int64Value else {
      throw CocoaError(.coderInvalidValue)
    }
    self.actionId = actionId
    self.occurrenceId = occurrenceId
    self.action = action
    self.occurredAtMillis = occurredAtMillis
    snoozeUntilMillis = (json["snoozeUntilMillis"] as? NSNumber)?.int64Value
  }

  var dictionary: [String: Any] {
    var value: [String: Any] = [
      "actionId": actionId,
      "occurrenceId": occurrenceId,
      "action": action,
      "occurredAtMillis": occurredAtMillis,
    ]
    if let snoozeUntilMillis { value["snoozeUntilMillis"] = snoozeUntilMillis }
    return value
  }
}

@main
@objc class AppDelegate: FlutterAppDelegate {
  private let secureStore = SecureFileStore()
  private var actionChannel: FlutterMethodChannel?
  private let reminderPrefix = "reminder/"
  private let actionPrefix = "native-reminder-action/"
  private let deliveredMarkerPrefix = "delivered-reminder/"
  private let deliveredLock = NSLock()
  // iOS never queues more than this many pending local notification
  // requests per app; anything beyond it is silently dropped when added.
  private let maxPendingNotifications = 64
  // Bumped whenever native reminder state is invalidated wholesale -- today
  // that is a sign-out or authorization change, which Dart signals through
  // clearAllReminderState. A snooze that began before such a reset must not
  // reinstall reminders for the account that has since gone away, so every
  // asynchronous hop in the snooze path re-checks this against the value it
  // captured on entry. Only touched on the main queue.
  private var reminderStateGeneration = 0

  override func application(
    _ application: UIApplication,
    didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
  ) -> Bool {
    GeneratedPluginRegistrant.register(with: self)
    let result = super.application(application, didFinishLaunchingWithOptions: launchOptions)
    guard let controller = window?.rootViewController as? FlutterViewController else {
      return result
    }
    UNUserNotificationCenter.current().delegate = self
    configureCategories()
    configureSecureStore(controller.binaryMessenger)
    configureReminders(controller.binaryMessenger)
    configureActions(controller.binaryMessenger)
    application.registerForRemoteNotifications()
    return result
  }

  private func configureSecureStore(_ messenger: FlutterBinaryMessenger) {
    FlutterMethodChannel(
      name: "in.varunsv.dosehearth/secure_store",
      binaryMessenger: messenger
    ).setMethodCallHandler { [weak self] call, result in
      guard let self else { return result(FlutterError(code: "unavailable", message: nil, details: nil)) }
      do {
        let args = call.arguments as? [String: Any]
        let key = args?["key"] as? String
        switch call.method {
        case "put":
          guard let key, let value = args?["value"] as? String, !key.isEmpty, !value.isEmpty else {
            throw CocoaError(.validationMissingMandatoryProperty)
          }
          try secureStore.put(key, value); result(nil)
        case "putIfAbsent":
          guard let key, let value = args?["value"] as? String, !key.isEmpty, !value.isEmpty else {
            throw CocoaError(.validationMissingMandatoryProperty)
          }
          result(try secureStore.putIfAbsent(key, value))
        case "get":
          guard let key, !key.isEmpty else { throw CocoaError(.validationMissingMandatoryProperty) }
          result(try secureStore.get(key))
        case "delete":
          guard let key, !key.isEmpty else { throw CocoaError(.validationMissingMandatoryProperty) }
          try secureStore.delete(key); result(nil)
        case "keys":
          result(try secureStore.keys(prefix: args?["prefix"] as? String ?? ""))
        default: result(FlutterMethodNotImplemented)
        }
      } catch {
        result(FlutterError(code: "secure_store_error", message: "Secure local storage operation failed.", details: nil))
      }
    }
  }

  private func configureReminders(_ messenger: FlutterBinaryMessenger) {
    FlutterMethodChannel(
      name: "in.varunsv.dosehearth/reminders",
      binaryMessenger: messenger
    ).setMethodCallHandler { [weak self] call, result in
      guard let self else { return result(FlutterError(code: "unavailable", message: nil, details: nil)) }
      switch call.method {
      case "replaceSchedule": replaceSchedule(call.arguments, result: result)
      case "cancelOccurrence":
        guard let id = (call.arguments as? [String: Any])?["occurrenceId"] as? String else {
          return result(FlutterError(code: "invalid_argument", message: "occurrenceId is required.", details: nil))
        }
        cancelOccurrence(id) { result(nil) }
      case "snoozeOccurrence":
        guard let args = call.arguments as? [String: Any],
              let id = args["occurrenceId"] as? String,
              let millis = (args["durationMillis"] as? NSNumber)?.doubleValue else {
          return result(FlutterError(code: "invalid_argument", message: "Snooze arguments are required.", details: nil))
        }
        // Completion, not fire-and-forget: Dart awaits this call and treats a
        // failure as "could not reschedule the local alert". Returning before
        // reconciliation, cancellation, and the rebuilt requests finish made
        // that await meaningless and the failure branch unreachable.
        //
        // The outcome has to reach Dart as well. Discarding it here reported
        // success for a snooze that was suppressed by a sign-out, refused
        // because the record was gone, or rejected by iOS -- which is the
        // same unreachable failure branch, one level further out.
        snoozeOccurrence(id, duration: millis / 1000) { succeeded in
          guard succeeded else {
            return result(FlutterError(
              code: "snooze_not_rescheduled",
              message: "The snooze could not be rescheduled on this device.",
              details: nil
            ))
          }
          result(nil)
        }
      case "clearAllReminderState": clearAllReminderState(result)
      case "exactSchedulingAvailable": result(true)
      case "notificationsAuthorized":
        UNUserNotificationCenter.current().getNotificationSettings {
          let authorized = $0.authorizationStatus == .authorized ||
            $0.authorizationStatus == .provisional
          DispatchQueue.main.async { result(authorized) }
        }
      case "requestNotificationAuthorization":
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .badge, .sound]) {
          granted, _ in DispatchQueue.main.async { result(granted) }
        }
      case "fullScreenReminderAvailable": result(false)
      case "openPlatformPermissionSettings":
        DispatchQueue.main.async {
          UIApplication.shared.open(URL(string: UIApplication.openSettingsURLString)!)
          result(nil)
        }
      default: result(FlutterMethodNotImplemented)
      }
    }
  }

  private func configureActions(_ messenger: FlutterBinaryMessenger) {
    let channel = FlutterMethodChannel(
      name: "in.varunsv.dosehearth/reminder_actions",
      binaryMessenger: messenger
    )
    actionChannel = channel
    channel.setMethodCallHandler { [weak self] call, result in
      guard let self else { return result(FlutterError(code: "unavailable", message: nil, details: nil)) }
      do {
        switch call.method {
        case "takePendingAction":
          reconcileDeliveredNotifications {
            do {
              result(try self.pendingActions().first?.dictionary)
            } catch {
              result(FlutterError(code: "reminder_action_error", message: "Reminder action storage failed.", details: nil))
            }
          }
        case "takePendingActions":
          reconcileDeliveredNotifications {
            do {
              result(try self.pendingActions().map(\.dictionary))
            } catch {
              result(FlutterError(code: "reminder_action_error", message: "Reminder action storage failed.", details: nil))
            }
          }
        case "acknowledgeAction":
          guard let id = (call.arguments as? [String: Any])?["actionId"] as? String else {
            throw CocoaError(.validationMissingMandatoryProperty)
          }
          try secureStore.delete("\(actionPrefix)\(id)"); result(nil)
        default: result(FlutterMethodNotImplemented)
        }
      } catch {
        result(FlutterError(code: "reminder_action_error", message: "Reminder action storage failed.", details: nil))
      }
    }
  }

  private func replaceSchedule(_ arguments: Any?, result: @escaping FlutterResult) {
    // Capture notifications iOS delivered while the process was suspended
    // before removing/replacing the pending native horizon.
    reconcileDeliveredNotifications { [weak self] in
      guard let self else {
        return result(FlutterError(code: "unavailable", message: nil, details: nil))
      }
      performReplaceSchedule(arguments, result: result)
    }
  }

  private func performReplaceSchedule(_ arguments: Any?, result: @escaping FlutterResult) {
    guard let values = (arguments as? [String: Any])?["occurrences"] as? [[String: Any]] else {
      return result(FlutterError(code: "invalid_argument", message: "occurrences is required.", details: nil))
    }
    UNUserNotificationCenter.current().removeAllPendingNotificationRequests()
    removeDeliveredDoseNotifications()
    do {
      for key in try secureStore.keys(prefix: reminderPrefix) { try secureStore.delete(key) }
      for key in try secureStore.keys(prefix: deliveredMarkerPrefix) { try secureStore.delete(key) }
      var requests: [(Date, UNNotificationRequest)] = []
      for item in values {
        guard let id = item["occurrenceId"] as? String,
              (item["scheduledAtMillis"] as? NSNumber)?.doubleValue != nil else { continue }
        try secureStore.put("\(reminderPrefix)\(id)", String(data: try JSONSerialization.data(withJSONObject: item), encoding: .utf8)!)
        requests.append(contentsOf: notificationRequests(for: item, excluding: []))
      }
      let selected = requests.sorted { $0.0 < $1.0 }.prefix(maxPendingNotifications)
      let group = DispatchGroup()
      let errorLock = NSLock()
      var firstError: Error?
      for (_, request) in selected {
        group.enter()
        UNUserNotificationCenter.current().add(request) { error in
          if let error {
            errorLock.lock()
            if firstError == nil { firstError = error }
            errorLock.unlock()
          }
          group.leave()
        }
      }
      group.notify(queue: .main) {
        firstError == nil ? result(nil) : result(FlutterError(code: "reminder_schedule_error", message: "Could not schedule iOS notifications.", details: nil))
      }
    } catch {
      result(FlutterError(code: "reminder_schedule_error", message: "Could not persist iOS reminders.", details: nil))
    }
  }

  /// Builds the notification requests a persisted reminder item still owes,
  /// skipping any identifier already present in `excludedIdentifiers` (already
  /// pending, or already delivered and recorded under `deliveredMarkerPrefix`).
  private func notificationRequests(
    for item: [String: Any],
    excluding excludedIdentifiers: Set<String>,
    referenceDate: Date = Date()
  ) -> [(Date, UNNotificationRequest)] {
    guard let id = item["occurrenceId"] as? String,
          let millis = (item["scheduledAtMillis"] as? NSNumber)?.doubleValue else { return [] }
    let interval = (item["reAlertIntervalSeconds"] as? NSNumber)?.doubleValue ?? 900
    let maxReAlerts = (item["maxReAlerts"] as? NSNumber)?.intValue ?? 2
    let currentCount = (item["reAlertCount"] as? NSNumber)?.intValue ?? 0
    let hasBeenShown = (item["hasBeenShown"] as? Bool) ?? false
    let remainingReAlerts = max(0, maxReAlerts - currentCount)
    let requestCount = hasBeenShown ? remainingReAlerts : remainingReAlerts + 1
    // Offset 0 is reserved for the "shown" notification, fired at most once
    // per occurrence. Once it has fired, each subsequent re-alert claims
    // the next offset that has never been used before (1 + however many
    // re-alerts have already happened) instead of restarting from 0:
    // rebuilding the schedule (e.g. after a server sync updates
    // hasBeenShown/reAlertCount) must not reissue an already-delivered
    // identifier under a different deliveryAction, or the server rejects
    // the resulting upload as a mismatch against what it already recorded
    // for that same event ID.
    let startOffset = hasBeenShown ? 1 + currentCount : 0
    let scheduledDate = Date(timeIntervalSince1970: millis / 1000)
    let firstFire = max(referenceDate.addingTimeInterval(1), scheduledDate)
    var result: [(Date, UNNotificationRequest)] = []
    for index in 0..<requestCount {
      let offset = startOffset + index
      let identifier = "dosehearth.\(id).\(offset)"
      if excludedIdentifiers.contains(identifier) { continue }
      let fire = firstFire.addingTimeInterval(Double(index) * interval)
      let content = UNMutableNotificationContent()
      content.title = "DoseHearth reminder"
      content.body = "Open DoseHearth to resolve this dose."
      content.sound = .default
      content.categoryIdentifier = reminderCategory(for: item)
      content.userInfo = [
        "occurrenceId": id,
        "deliveryAction": index == 0 && !hasBeenShown ? "shown" : "re_alerted",
      ]
      let trigger = UNTimeIntervalNotificationTrigger(
        timeInterval: max(1, fire.timeIntervalSinceNow),
        repeats: false
      )
      result.append((fire, UNNotificationRequest(identifier: identifier, content: content, trigger: trigger)))
    }
    return result
  }

  /// iOS caps pending local notifications at `maxPendingNotifications`; a
  /// household with more outstanding reminders than that only has its
  /// soonest-due ones scheduled by `performReplaceSchedule`; the rest stay
  /// persisted but unscheduled. Call this whenever a notification is
  /// consumed (delivered, or cancelled because a dose was resolved) to top
  /// the pending horizon back up from that backlog, nearest-due first.
  private func refillScheduleIfNeeded() {
    let center = UNUserNotificationCenter.current()
    center.getPendingNotificationRequests { [weak self] pending in
      guard let self else { return }
      let capacity = self.maxPendingNotifications - pending.count
      guard capacity > 0 else { return }
      let scheduledIdentifiers = Set(pending.map(\.identifier))
      self.refill(capacity: capacity, scheduledIdentifiers: scheduledIdentifiers)
    }
  }

  private func refill(capacity: Int, scheduledIdentifiers: Set<String>) {
    do {
      let deliveredIdentifiers = Set(
        try secureStore.keys(prefix: deliveredMarkerPrefix).map {
          String($0.dropFirst(deliveredMarkerPrefix.count))
        }
      )
      let excludedIdentifiers = scheduledIdentifiers.union(deliveredIdentifiers)
      var candidates: [(Date, UNNotificationRequest)] = []
      for key in try secureStore.keys(prefix: reminderPrefix) {
        guard let raw = try secureStore.get(key),
              let data = raw.data(using: .utf8),
              let item = try JSONSerialization.jsonObject(with: data) as? [String: Any] else { continue }
        candidates.append(contentsOf: notificationRequests(for: item, excluding: excludedIdentifiers))
      }
      let selected = candidates.sorted { $0.0 < $1.0 }.prefix(capacity)
      for (_, request) in selected {
        // Deliberately the one add whose error is not propagated, because
        // there is no caller waiting on it: the refill only tops the pending
        // horizon back up behind whatever triggered it. A request iOS rejects
        // never becomes pending, so the next refill recomputes capacity from
        // what iOS actually holds and offers the same candidate again. This
        // file emits no logging anywhere, and an occurrence identifier is not
        // something to start writing to the device console for.
        UNUserNotificationCenter.current().add(request, withCompletionHandler: nil)
      }
    } catch {
      // Best effort: if persisted reminder state can't be read, the
      // currently pending notifications are left as they are rather than
      // failing whatever triggered this refill.
    }
  }

  private func cancelOccurrence(_ id: String, completion: @escaping () -> Void) {
    cancelPendingRequests(id) {
      try? self.secureStore.delete("\(self.reminderPrefix)\(id)")
      self.refillScheduleIfNeeded()
      completion()
    }
  }

  private func cancelPendingRequests(_ id: String, completion: @escaping () -> Void) {
    let center = UNUserNotificationCenter.current()
    center.getPendingNotificationRequests { requests in
      let ids = requests.map(\.identifier).filter { $0.hasPrefix("dosehearth.\(id).") }
      center.removePendingNotificationRequests(withIdentifiers: ids)
      center.getDeliveredNotifications { notifications in
        let deliveredIds = notifications.map { $0.request.identifier }
          .filter { $0.hasPrefix("dosehearth.\(id).") }
        center.removeDeliveredNotifications(withIdentifiers: deliveredIds)
        DispatchQueue.main.async { completion() }
      }
    }
  }

  private func removeDeliveredDoseNotifications() {
    let center = UNUserNotificationCenter.current()
    center.getDeliveredNotifications { notifications in
      let ids = notifications.map { $0.request.identifier }
        .filter { $0.hasPrefix("dosehearth.") }
      center.removeDeliveredNotifications(withIdentifiers: ids)
    }
  }

  private func clearAllReminderState(_ result: @escaping FlutterResult) {
    reminderStateGeneration &+= 1
    let center = UNUserNotificationCenter.current()
    center.removeAllPendingNotificationRequests()
    center.removeAllDeliveredNotifications()
    do {
      for prefix in [reminderPrefix, actionPrefix, deliveredMarkerPrefix] {
        for key in try secureStore.keys(prefix: prefix) {
          try secureStore.delete(key)
        }
      }
      result(nil)
    } catch {
      result(FlutterError(
        code: "reminder_clear_error",
        message: "Could not clear native reminder state.",
        details: nil
      ))
    }
  }

  /// How an occurrence's persisted reminder record reads right now.
  private enum StoredReminder {
    /// A readable record. Its policy drives the snooze.
    case present([String: Any])
    /// No record under this key. cancelOccurrence() deletes it when a dose is
    /// resolved and clearAllReminderState() removes every one of them, so an
    /// absent record means nothing may be reinstalled for this occurrence.
    case absent
    /// A record exists but could not be read. That is not evidence the
    /// occurrence was resolved, so a generic snooze stays available.
    case unreadable
  }

  private func storedReminder(_ id: String) -> StoredReminder {
    do {
      guard let raw = try secureStore.get("\(reminderPrefix)\(id)") else { return .absent }
      guard let data = raw.data(using: .utf8),
            let item = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
        return .unreadable
      }
      return .present(item)
    } catch {
      return .unreadable
    }
  }

  private func snoozeOccurrence(
    _ id: String,
    duration: TimeInterval,
    completion: @escaping (Bool) -> Void
  ) {
    // Captured before the first asynchronous hop. Every later step compares
    // against it, so a sign-out that lands mid-snooze suppresses the rest of
    // this sequence instead of reinstalling reminders for the account that
    // just went away.
    let generation = reminderStateGeneration
    // The persisted item's `reAlertCount` only reflects what Dart knew as of
    // the last `replaceSchedule` sync. Re-alerts iOS has since delivered
    // natively (while the app was backgrounded, or simply not yet synced
    // back) are not in that count yet, so they must be counted here too --
    // otherwise a snooze could reissue re-alerts beyond the regimen's
    // configured maximum.
    UNUserNotificationCenter.current().getDeliveredNotifications { [weak self] delivered in
      let deliveredReAlerts = delivered.filter { notification in
        notification.request.identifier.hasPrefix("dosehearth.\(id).") &&
          (notification.request.content.userInfo["deliveryAction"] as? String) == "re_alerted"
      }.count
      DispatchQueue.main.async {
        guard let self else { return completion(false) }
        guard self.reminderStateGeneration == generation else { return completion(false) }
        self.performSnooze(
          id,
          duration: duration,
          deliveredReAlerts: deliveredReAlerts,
          generation: generation,
          completion: completion
        )
      }
    }
  }

  private func performSnooze(
    _ id: String,
    duration: TimeInterval,
    deliveredReAlerts: Int,
    generation: Int,
    completion: @escaping (Bool) -> Void
  ) {
    var interval: TimeInterval = 900
    var remainingReAlerts = 2
    var categoryIdentifier = "DOSEHEARTH_DOSE"
    // refillScheduleIfNeeded() rebuilds candidates from the persisted record,
    // so it is only safe once that record has been written back saying its
    // re-alerts are spent. Every path that leaves the record unwritten -- an
    // encode failure, a store write failure, or a record that could not be
    // read at all -- must keep this false, or the refill re-adds the original
    // sequence on top of the snooze and exceeds the regimen's policy.
    var refillIsSafe = false
    // Whether the snooze honours the regimen's configured re-alert policy.
    // A generic snooze still gets installed when the policy is unreadable,
    // but the caller is told it was not honoured rather than being handed a
    // plain success.
    var policyHonoured = true
    switch storedReminder(id) {
    case .absent:
      // Resolved, cancelled, or cleared while this snooze was in flight.
      // Scheduling from a record that no longer exists would resurrect a
      // reminder for an occurrence the user has already dealt with, so drop
      // anything still pending for it and stop.
      return cancelPendingRequests(id) { completion(false) }
    case .unreadable:
      // A generic snooze remains available if the persisted policy is
      // unreadable, but nothing about that record can be trusted: its
      // re-alert count was never consumed, so the refill stays off and the
      // caller is told the policy could not be applied.
      policyHonoured = false
    case .present(var item):
      do {
        interval = (item["reAlertIntervalSeconds"] as? NSNumber)?.doubleValue ?? interval
        let maximum = (item["maxReAlerts"] as? NSNumber)?.intValue ?? remainingReAlerts
        let syncedCompleted = (item["reAlertCount"] as? NSNumber)?.intValue ?? 0
        remainingReAlerts = AppDelegate.remainingReAlerts(
          maximum: maximum,
          syncedCompleted: syncedCompleted,
          deliveredReAlerts: deliveredReAlerts
        )
        categoryIdentifier = reminderCategory(for: item)

        // refillScheduleIfNeeded() below rebuilds candidates from this same
        // persisted record via notificationRequests(), which fires relative
        // to the record's scheduledAtMillis -- still the occurrence's
        // original (already past) due time, since nothing here has updated
        // it. Left unpatched, that refill would re-add the original
        // re-alert sequence at an almost-immediate fire time alongside the
        // snooze sequence scheduled below, exceeding the regimen's re-alert
        // policy. Persist reAlertCount as fully consumed so
        // notificationRequests() computes zero further requests for this
        // occurrence until the next real replaceSchedule sync from Dart
        // -- which already reflects post-snooze state -- takes over again.
        item["reAlertCount"] = maximum
        item["hasBeenShown"] = true
        let updated = try JSONSerialization.data(withJSONObject: item)
        guard let encoded = String(data: updated, encoding: .utf8) else {
          throw CocoaError(.fileWriteInapplicableStringEncoding)
        }
        try secureStore.put("\(reminderPrefix)\(id)", encoded)
        refillIsSafe = true
      } catch {
        // The consumed count never reached storage, so the record still
        // advertises unspent re-alerts. The snooze itself is still worth
        // scheduling, but the refill is exactly what would duplicate
        // re-alerts from that stale record, so it stays off -- and the
        // caller is told the request was not fully honoured. The previous
        // version documented this intent but had no flag to act on it, so
        // the refill ran anyway.
        policyHonoured = false
      }
    }
    let snoozeInterval = interval
    // An explicit snooze always earns one follow-up alert. Beyond that, keep
    // the total automatic re-alert count within the regimen policy.
    let snoozeRequestCount = max(1, remainingReAlerts)
    // Distinct per snooze so a rebuilt alert never reuses a previous
    // sequence's identifier, which iOS would treat as a replacement.
    let notificationGeneration = UUID().uuidString
    let shouldRefill = refillIsSafe
    let honoursPolicy = policyHonoured
    cancelPendingRequests(id) { [weak self] in
      guard let self else { return completion(false) }
      // cancelPendingRequests() hops through two UNUserNotificationCenter
      // callbacks; a sign-out can land inside that window too.
      guard self.reminderStateGeneration == generation else {
        return completion(false)
      }
      let pending = DispatchGroup()
      // UNUserNotificationCenter invokes each add completion on its own
      // queue, so the shared failure record needs a lock of its own.
      let outcomeLock = NSLock()
      var addFailed = false
      var identifiers: [String] = []
      for offset in 0..<snoozeRequestCount {
        let content = UNMutableNotificationContent()
        content.title = "DoseHearth reminder"
        content.body = "Open DoseHearth to view the reminder."
        content.sound = .default
        content.categoryIdentifier = categoryIdentifier
        content.userInfo = [
          "occurrenceId": id,
          "deliveryAction": "re_alerted",
        ]
        let identifier = "dosehearth.\(id).snooze.\(notificationGeneration).\(offset)"
        identifiers.append(identifier)
        pending.enter()
        UNUserNotificationCenter.current().add(
          UNNotificationRequest(
            identifier: identifier,
            content: content,
            trigger: UNTimeIntervalNotificationTrigger(
              timeInterval: max(1, duration + Double(offset) * snoozeInterval),
              repeats: false
            )
          )
        ) { error in
          // Discarding this error reported a snooze as installed when iOS
          // had refused it -- for instance once the 64-request limit is
          // reached, which this app deliberately runs close to.
          if error != nil {
            outcomeLock.lock()
            addFailed = true
            outcomeLock.unlock()
          }
          pending.leave()
        }
      }
      let scheduledIdentifiers = identifiers
      // Only now is the snooze actually installed, so only now may the
      // awaiting Dart caller be told anything about it.
      pending.notify(queue: .main) {
        outcomeLock.lock()
        let failed = addFailed
        outcomeLock.unlock()
        // A sign-out can also land while the adds are in flight.
        // clearAllReminderState() swept everything it could see, but these
        // requests were installed after that sweep, so they would outlive
        // the account they belong to. Remove them before failing.
        guard self.reminderStateGeneration == generation else {
          UNUserNotificationCenter.current()
            .removePendingNotificationRequests(withIdentifiers: scheduledIdentifiers)
          return completion(false)
        }
        // A partially installed sequence is left in place deliberately: for
        // a medication reminder some alert beats silence, and the caller is
        // being told it failed either way. The refill stays off so nothing
        // tries to make up the difference from a record that may be stale.
        if failed { return completion(false) }
        if shouldRefill { self.refillScheduleIfNeeded() }
        completion(honoursPolicy)
      }
    }
  }

  /// Automatic re-alerts still owed for an occurrence.
  ///
  /// ``syncedCompleted`` is what Dart last wrote into the persisted record;
  /// ``deliveredReAlerts`` is what iOS has delivered natively since. The
  /// larger of the two is what has actually been spent.
  ///
  /// Pure and free of any ``UNUserNotificationCenter`` or store dependency so
  /// it can be exercised directly the moment this target gains a test host.
  static func remainingReAlerts(
    maximum: Int,
    syncedCompleted: Int,
    deliveredReAlerts: Int
  ) -> Int {
    max(0, maximum - max(syncedCompleted, deliveredReAlerts))
  }

  private func configureCategories() {
    let taken = UNNotificationAction(identifier: "taken", title: "Taken")
    let snooze = UNNotificationAction(identifier: "snoozed", title: "Snooze")
    UNUserNotificationCenter.current().setNotificationCategories([
      UNNotificationCategory(
        identifier: "DOSEHEARTH_DOSE",
        actions: [taken, snooze],
        intentIdentifiers: [],
        options: [.customDismissAction]
      ),
      UNNotificationCategory(
        identifier: "DOSEHEARTH_TAKEN_ONLY",
        actions: [taken],
        intentIdentifiers: [],
        options: [.customDismissAction]
      ),
      UNNotificationCategory(
        identifier: "DOSEHEARTH_SNOOZE_ONLY",
        actions: [snooze],
        intentIdentifiers: [],
        options: [.customDismissAction]
      ),
      UNNotificationCategory(
        identifier: "DOSEHEARTH_READ_ONLY",
        actions: [],
        intentIdentifiers: [],
        options: [.customDismissAction]
      )
    ])
  }

  private func reminderCategory(for item: [String: Any]) -> String {
    let actions = item["allowedActions"] as? [String] ?? []
    let canTake = actions.contains("taken")
    let canSnooze = actions.contains("snoozed")
    if canTake && canSnooze { return "DOSEHEARTH_DOSE" }
    if canTake { return "DOSEHEARTH_TAKEN_ONLY" }
    if canSnooze { return "DOSEHEARTH_SNOOZE_ONLY" }
    return "DOSEHEARTH_READ_ONLY"
  }

  override func userNotificationCenter(
    _ center: UNUserNotificationCenter,
    willPresent notification: UNNotification,
    withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void
  ) {
    persistDeliveredNotification(notification, emit: true)
    // This notification firing just freed a slot in the 64-request cap;
    // top the schedule back up from any backlog that didn't fit earlier.
    refillScheduleIfNeeded()
    completionHandler([.banner, .list, .sound])
  }

  override func userNotificationCenter(
    _ center: UNUserNotificationCenter,
    didReceive response: UNNotificationResponse,
    withCompletionHandler completionHandler: @escaping () -> Void
  ) {
    guard let id = response.notification.request.content.userInfo["occurrenceId"] as? String else {
      return completionHandler()
    }
    if response.actionIdentifier == "snoozed" {
      let until = Int64(Date().addingTimeInterval(600).timeIntervalSince1970 * 1000)
      // Durable first: the encrypted action record is what Dart reconciles
      // from, and it has to survive even when the native reschedule below is
      // suppressed because the occurrence was already resolved or the account
      // signed out.
      persistAndEmit(NativeReminderAction(occurrenceId: id, action: "snoozed", snoozeUntilMillis: until))
      // iOS may suspend the app as soon as this handler reports completion.
      // The previous `defer` released it immediately, so the reschedule raced
      // suspension and could be cut short; hold it until the rebuilt requests
      // are actually installed.
      snoozeOccurrence(id, duration: 600) { _ in completionHandler() }
      return
    }
    defer { completionHandler() }
    if response.actionIdentifier == "taken" {
      persistAndEmit(NativeReminderAction(occurrenceId: id, action: "taken"))
      cancelOccurrence(id) {}
    } else if response.actionIdentifier == UNNotificationDismissActionIdentifier {
      persistAndEmit(NativeReminderAction(occurrenceId: id, action: "dismissed"))
    } else if response.actionIdentifier == UNNotificationDefaultActionIdentifier {
      persistDeliveredNotification(response.notification, emit: true)
    }
  }

  private func reconcileDeliveredNotifications(_ completion: @escaping () -> Void) {
    UNUserNotificationCenter.current().getDeliveredNotifications { [weak self] notifications in
      guard let self else {
        DispatchQueue.main.async { completion() }
        return
      }
      for notification in notifications {
        persistDeliveredNotification(notification, emit: false)
      }
      DispatchQueue.main.async { completion() }
    }
  }

  private func persistDeliveredNotification(_ notification: UNNotification, emit: Bool) {
    let request = notification.request
    guard request.identifier.hasPrefix("dosehearth."),
          let occurrenceId = request.content.userInfo["occurrenceId"] as? String else { return }
    let markerKey = "\(deliveredMarkerPrefix)\(request.identifier)"
    let actionId = deterministicNotificationActionId(request.identifier)
    let deliveryAction = (request.content.userInfo["deliveryAction"] as? String) ?? "shown"
    let record = NativeReminderAction(
      actionId: actionId,
      occurrenceId: occurrenceId,
      action: deliveryAction,
      occurredAtMillis: Int64(notification.date.timeIntervalSince1970 * 1000)
    )

    deliveredLock.lock()
    defer { deliveredLock.unlock() }
    do {
      if try secureStore.get(markerKey) != nil { return }
      let data = try JSONSerialization.data(withJSONObject: record.dictionary)
      try secureStore.put("\(actionPrefix)\(record.actionId)", String(data: data, encoding: .utf8)!)
      try secureStore.put(markerKey, record.actionId)
      if emit {
        DispatchQueue.main.async { [weak self] in
          self?.actionChannel?.invokeMethod("onReminderAction", arguments: record.dictionary)
        }
      }
    } catch {
      // If persistence is interrupted before the marker is written, the same
      // deterministic event is reconstructed on the next reconciliation.
    }
  }

  private func deterministicNotificationActionId(_ identifier: String) -> String {
    var bytes = Array(SHA256.hash(data: Data(identifier.utf8)).prefix(16))
    bytes[6] = (bytes[6] & 0x0f) | 0x50
    bytes[8] = (bytes[8] & 0x3f) | 0x80
    let compact = bytes.map { String(format: "%02x", $0) }.joined()
    return [
      String(compact.prefix(8)),
      String(compact.dropFirst(8).prefix(4)),
      String(compact.dropFirst(12).prefix(4)),
      String(compact.dropFirst(16).prefix(4)),
      String(compact.dropFirst(20).prefix(12)),
    ].joined(separator: "-")
  }

  private func persistAndEmit(_ action: NativeReminderAction) {
    do {
      let data = try JSONSerialization.data(withJSONObject: action.dictionary)
      try secureStore.put("\(actionPrefix)\(action.actionId)", String(data: data, encoding: .utf8)!)
      DispatchQueue.main.async { [weak self] in
        self?.actionChannel?.invokeMethod("onReminderAction", arguments: action.dictionary)
      }
    } catch {
      // The encrypted action remains absent; Dart will not acknowledge it.
    }
  }

  private func pendingActions() throws -> [NativeReminderAction] {
    try secureStore.keys(prefix: actionPrefix).compactMap { key in
      guard let raw = try secureStore.get(key), let data = raw.data(using: .utf8),
            let json = try JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
      return try NativeReminderAction(json: json)
    }.sorted { $0.occurredAtMillis < $1.occurredAtMillis }
  }
}
