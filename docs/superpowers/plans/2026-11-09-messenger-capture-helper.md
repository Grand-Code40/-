# Messenger capture helper implementation plan

> **For agentic workers:** Use superpowers:executing-plans for this component; the root agent integrates the service and UI separately.

**Goal:** Offer conditional two-source VoIP capture through the existing authorized Shizuku shell process.

**Architecture:** A runtime probe identifies one whitelisted active voice playback UID with a matching unsilenced microphone client. A UID-and-usage filtered loopback-render AudioPolicy supplies RX; a privacy-insensitive VOICE_COMMUNICATION AudioRecord supplies TX. The existing shell-owned pipe carries mixed 16 kHz mono PCM and independent RX/TX statistics.

**Tech stack:** Kotlin, Android 14+ runtime APIs/reflection, Shizuku AIDL, existing WaveWriter.

**Spec:** Current user request for ordinary WhatsApp, Telegram and Discord calls; parent agent owns lifecycle, opt-in, ASR and per-call Drive consent.

## Global constraints

- No root, permission granting, routing changes, notification access, global playback capture, or privileged opt-out override.
- Require UID 2000 and actual runtime permissions; SDK alone never proves compatibility.
- Keep existing SIM AudioSource.VOICE_CALL behavior.
- All build/test temporary files remain on D:; root agent serializes Gradle.
- Two-sided signal is technical evidence only; real-phone listening remains necessary.

## Review focus

- Missing shell grant or hidden method: return unsupported and release every resource.
- Another app or simultaneous call: do not select an ambiguous conversation.
- Target loses microphone or call ends: stop both capture streams.
- Stop during startup, blocked read, owner death: no orphan policy or recorder.
- One-sided audio and short blips: do not claim a usable two-sided recording.

## Component steps

- [x] Write MessengerCaptureRulesTest for permissions/API floor, exact target eligibility, two-sided evidence and saturating-safe averaging.
- [x] Root runs isolated RED; direct Kotlin compiler confirmed unresolved MessengerCaptureRules before source existed. JVM suite subsequently passed 10 tests.
- [x] Implement MessengerCaptureRules plus MessengerCapture platform helper. No AudioPolicy registration during probe.
- [x] Extend IShellRecorder with probeMessenger(int[]) and startMessenger(IBinder,int), preserving original transaction IDs.
- [x] Extend ShellRecorder cleanup/status and call the helper only for explicitly requested messenger capture.
- [ ] Root runs unit tests and APK compilation; review cleanup and Binder ownership manually.
- [ ] Real-device acceptance remains pending: verify both local and remote speech, normal earpiece/headset, lock screen, stop, and following SIM call.

Review corrections before packaging: use CHANNEL_OUT_MONO for the playback policy and CHANNEL_IN_MONO for TX; verify the created RX is mono 16 kHz. Stop requests set a volatile flag immediately and use at most one daemon stopper per capture, leaving the existing owner timeout effective even if firmware blocks. No device, account or permission was changed by this component task.
