package ru.transcription.calls;
import android.os.ParcelFileDescriptor;
import android.os.Bundle;
interface IShellRecorder {
    ParcelFileDescriptor start(IBinder lifetime) = 0;
    Bundle stop() = 1;
    Bundle status() = 2;
    Bundle probeMessenger(in int[] allowedUids) = 3;
    ParcelFileDescriptor startMessenger(IBinder lifetime, int uid) = 4;
    void destroy() = 16777114;
}
