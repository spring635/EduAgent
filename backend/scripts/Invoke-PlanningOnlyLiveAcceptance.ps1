[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('Run', 'FinalizeOnly')]
    [string]$Mode,

    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$')]
    [string]$SessionId,

    [Parameter(Mandatory = $true)]
    [string]$Worktree,

    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[0-9a-fA-F]{40}$')]
    [string]$ExpectedHead,

    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[0-9a-fA-F]{64}$')]
    [string]$ExpectedRunnerSha256,

    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[0-9a-fA-F]{64}$')]
    [string]$ExpectedSupervisorSha256,

    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[0-9a-fA-F]{64}$')]
    [string]$ExpectedPythonSha256,

    [string]$ProviderEnv = '',

    [Parameter(Mandatory = $true)]
    [string]$FinalAudit,

    [Parameter(Mandatory = $true)]
    [string]$PythonExecutable
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Test-ReparsePoint {
    param([Parameter(Mandatory = $true)][string]$LiteralPath)
    if (-not (Test-Path -LiteralPath $LiteralPath)) {
        return $false
    }
    $attributes = [System.IO.File]::GetAttributes($LiteralPath)
    return (($attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0)
}

function Assert-NoReparseAncestors {
    param([Parameter(Mandatory = $true)][string]$LiteralPath)
    $item = Get-Item -LiteralPath $LiteralPath -Force
    $current = $item.FullName
    while (-not [string]::IsNullOrWhiteSpace($current)) {
        if (Test-ReparsePoint -LiteralPath $current) {
            throw 'planning_live_reparse_forbidden'
        }
        $parent = [System.IO.Directory]::GetParent($current)
        if ($null -eq $parent) {
            break
        }
        $current = $parent.FullName
    }
}

function Assert-ExistingLocalPath {
    param(
        [Parameter(Mandatory = $true)][string]$LiteralPath,
        [Parameter(Mandatory = $true)][bool]$Directory
    )
    if (-not [System.IO.Path]::IsPathRooted($LiteralPath) -or $LiteralPath -notmatch '^[A-Za-z]:\\' -or $LiteralPath.StartsWith('\\')) {
        throw 'planning_live_path_invalid'
    }
    if (-not (Test-Path -LiteralPath $LiteralPath)) {
        throw 'planning_live_path_missing'
    }
    $item = Get-Item -LiteralPath $LiteralPath -Force
    if ($item.PSIsContainer -ne $Directory -or (Test-ReparsePoint -LiteralPath $item.FullName)) {
        throw 'planning_live_path_type_invalid'
    }
    Assert-NoReparseAncestors -LiteralPath $item.FullName
    return $item.FullName
}

function Assert-NoReparseTree {
    param([Parameter(Mandatory = $true)][string]$LiteralRoot)
    $root = Assert-ExistingLocalPath -LiteralPath $LiteralRoot -Directory $true
    $stack = [System.Collections.Generic.Stack[string]]::new()
    $stack.Push($root)
    while ($stack.Count -gt 0) {
        $directory = $stack.Pop()
        if (Test-ReparsePoint -LiteralPath $directory) {
            throw 'planning_live_reparse_forbidden'
        }
        foreach ($entry in [System.IO.Directory]::EnumerateFileSystemEntries($directory)) {
            $attributes = [System.IO.File]::GetAttributes($entry)
            if (($attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw 'planning_live_reparse_forbidden'
            }
            if (($attributes -band [System.IO.FileAttributes]::Directory) -ne 0) {
                $stack.Push($entry)
            }
        }
    }
}

function Assert-OwnedSessionDirectory {
    param(
        [Parameter(Mandatory = $true)][string]$LiteralPath,
        [Parameter(Mandatory = $true)][string]$ExpectedParent,
        [Parameter(Mandatory = $true)][string]$ExpectedLeaf,
        [Parameter(Mandatory = $true)][string]$ExpectedOwnership
    )
    $resolvedParent = Assert-ExistingLocalPath -LiteralPath $ExpectedParent -Directory $true
    $resolved = Assert-ExistingLocalPath -LiteralPath $LiteralPath -Directory $true
    Assert-NoReparseTree -LiteralRoot $resolved
    $sentinel = Join-Path $resolved '.planning-live-owner'
    if (
        ([System.IO.Directory]::GetParent($resolved).FullName -cne $resolvedParent) -or
        ([System.IO.Path]::GetFileName($resolved) -cne $ExpectedLeaf) -or
        -not (Test-Path -LiteralPath $sentinel) -or
        (Get-Item -LiteralPath $sentinel -Force).PSIsContainer -or
        (Test-ReparsePoint -LiteralPath $sentinel) -or
        ([System.IO.File]::ReadAllText($sentinel, [System.Text.Encoding]::UTF8) -cne $ExpectedOwnership)
    ) {
        throw 'planning_live_session_ownership_invalid'
    }
    return $resolved
}

function Remove-OwnedAttemptLock {
    param(
        [Parameter(Mandatory = $true)][string]$LiteralPath,
        [Parameter(Mandatory = $true)][string]$ExpectedOwnership,
        [Parameter(Mandatory = $true)][string]$ExpectedIdentity
    )
    if ([string]::IsNullOrWhiteSpace($ExpectedIdentity)) {
        return $false
    }
    if (-not (Test-Path -LiteralPath $LiteralPath)) {
        return $false
    }
    $lockPin = $null
    try {
        $resolved = Assert-ExistingLocalPath -LiteralPath $LiteralPath -Directory $false
        $lockPin = Open-PlanningLivePathHandle -LiteralPath $resolved -Directory $false -PreventDeleteOrRename $true -DeleteAccess $true -ReadAccess $true -PreventWrite $true
        if (
            $lockPin.Identity -cne $ExpectedIdentity -or
            $lockPin.ReadUtf8Text(512) -cne $ExpectedOwnership
        ) {
            return $false
        }
        $lockPin.RequestDelete()
        $lockPin.Dispose()
        $lockPin = $null
        return -not (Test-Path -LiteralPath $resolved)
    }
    catch {
        return $false
    }
    finally {
        if ($null -ne $lockPin) {
            $lockPin.Dispose()
        }
    }
}

function Assert-NoLiveSessionPythonProcess {
    param(
        [Parameter(Mandatory = $true)][string]$LiteralRunnerPath,
        [Parameter(Mandatory = $true)][string]$ExpectedSessionId
    )
    try {
        $processes = Get-CimInstance -ClassName Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'"
        foreach ($candidate in $processes) {
            $commandLine = [string]$candidate.CommandLine
            $belongsToSession = (
                $commandLine.IndexOf($LiteralRunnerPath, [System.StringComparison]::OrdinalIgnoreCase) -ge 0 -or
                $commandLine.IndexOf(('planning_live_session=' + $ExpectedSessionId), [System.StringComparison]::Ordinal) -ge 0
            )
            if (
                -not [string]::IsNullOrWhiteSpace($commandLine) -and
                $belongsToSession -and
                $commandLine.IndexOf($ExpectedSessionId, [System.StringComparison]::Ordinal) -ge 0
            ) {
                throw 'planning_live_active_child_detected'
            }
        }
    }
    catch {
        if ($_.Exception.Message -eq 'planning_live_active_child_detected') {
            throw
        }
        throw 'planning_live_process_audit_failed'
    }
}

function Read-LockedUtf8File {
    param([Parameter(Mandatory = $true)][System.IO.FileStream]$Stream)
    if ($Stream.Length -lt 1 -or $Stream.Length -gt 512) {
        throw 'planning_live_attempt_lock_invalid'
    }
    $buffer = New-Object byte[] ([int]$Stream.Length)
    $Stream.Position = 0
    $offset = 0
    while ($offset -lt $buffer.Length) {
        $count = $Stream.Read($buffer, $offset, ($buffer.Length - $offset))
        if ($count -le 0) {
            throw 'planning_live_attempt_lock_invalid'
        }
        $offset += $count
    }
    $Stream.Position = 0
    return [System.Text.Encoding]::UTF8.GetString($buffer)
}

function Assert-HeldAttemptLock {
    param(
        [Parameter(Mandatory = $true)][System.IO.FileStream]$Stream,
        [Parameter(Mandatory = $true)][string]$LiteralPath,
        [Parameter(Mandatory = $true)][string]$ExpectedParent,
        [Parameter(Mandatory = $true)][string]$ExpectedLeaf,
        [Parameter(Mandatory = $true)][string]$ExpectedOwnershipPrefix,
        [Parameter(Mandatory = $true)][string]$ExpectedOwnership
    )
    $expectedPattern = '^' + [regex]::Escape($ExpectedOwnershipPrefix) + ';nonce=[0-9a-f]{32}$'
    if (
        $ExpectedOwnership -notmatch $expectedPattern -or
        -not $Stream.CanRead -or
        -not $Stream.CanWrite -or
        $Stream.SafeFileHandle.IsClosed -or
        $Stream.SafeFileHandle.IsInvalid
    ) {
        throw 'planning_live_attempt_lock_invalid'
    }
    $resolvedParent = Assert-ExistingLocalPath -LiteralPath $ExpectedParent -Directory $true
    $resolved = Assert-ExistingLocalPath -LiteralPath $LiteralPath -Directory $false
    if (
        ([System.IO.Directory]::GetParent($resolved).FullName -cne $resolvedParent) -or
        ([System.IO.Path]::GetFileName($resolved) -cne $ExpectedLeaf) -or
        ([System.IO.Path]::GetFullPath($Stream.Name) -cne $resolved) -or
        ((Read-LockedUtf8File -Stream $Stream) -cne $ExpectedOwnership)
    ) {
        throw 'planning_live_attempt_lock_invalid'
    }
    return $resolved
}

function Initialize-PlanningLivePathIdentityType {
    if ($null -ne ('EduAGent.PlanningLivePathHandle' -as [type])) {
        return
    }
    $source = @'
using System;
using System.ComponentModel;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32.SafeHandles;

namespace EduAGent
{
    public sealed class PlanningLivePathHandle : IDisposable
    {
        private const uint FileShareRead = 0x00000001;
        private const uint FileShareWrite = 0x00000002;
        private const uint FileShareDelete = 0x00000004;
        private const uint DeleteAccess = 0x00010000;
        private const uint GenericRead = 0x80000000;
        private const uint OpenExisting = 3;
        private const uint FileFlagOpenReparsePoint = 0x00200000;
        private const uint FileFlagBackupSemantics = 0x02000000;
        private const uint FileAttributeDirectory = 0x00000010;
        private const uint FileAttributeReparsePoint = 0x00000400;

        [StructLayout(LayoutKind.Sequential)]
        private struct ByHandleFileInformation
        {
            internal uint FileAttributes;
            internal System.Runtime.InteropServices.ComTypes.FILETIME CreationTime;
            internal System.Runtime.InteropServices.ComTypes.FILETIME LastAccessTime;
            internal System.Runtime.InteropServices.ComTypes.FILETIME LastWriteTime;
            internal uint VolumeSerialNumber;
            internal uint FileSizeHigh;
            internal uint FileSizeLow;
            internal uint NumberOfLinks;
            internal uint FileIndexHigh;
            internal uint FileIndexLow;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct FileDispositionInformation
        {
            [MarshalAs(UnmanagedType.U1)]
            internal bool DeleteFile;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern SafeFileHandle CreateFileW(
            string fileName,
            uint desiredAccess,
            uint shareMode,
            IntPtr securityAttributes,
            uint creationDisposition,
            uint flagsAndAttributes,
            IntPtr templateFile);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool GetFileInformationByHandle(
            SafeFileHandle file,
            out ByHandleFileInformation information);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool SetFileInformationByHandle(
            SafeFileHandle file,
            int informationClass,
            ref FileDispositionInformation information,
            uint bufferSize);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool GetFileSizeEx(
            SafeFileHandle file,
            out long fileSize);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool SetFilePointerEx(
            SafeFileHandle file,
            long distance,
            out long newPosition,
            uint moveMethod);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool ReadFile(
            SafeFileHandle file,
            byte[] buffer,
            uint bytesToRead,
            out uint bytesRead,
            IntPtr overlapped);

        private readonly SafeFileHandle handle;

        private PlanningLivePathHandle(
            SafeFileHandle handle,
            ByHandleFileInformation information)
        {
            this.handle = handle;
            Identity = FormatIdentity(information);
            IsDirectory = (information.FileAttributes & FileAttributeDirectory) != 0;
            IsReparsePoint = (information.FileAttributes & FileAttributeReparsePoint) != 0;
        }

        private static string FormatIdentity(ByHandleFileInformation information)
        {
            ulong fileIndex = ((ulong)information.FileIndexHigh << 32) |
                information.FileIndexLow;
            return information.VolumeSerialNumber.ToString("X8", CultureInfo.InvariantCulture) +
                ":" + fileIndex.ToString("X16", CultureInfo.InvariantCulture);
        }

        public string Identity { get; private set; }
        public bool IsDirectory { get; private set; }
        public bool IsReparsePoint { get; private set; }

        public string GetCurrentIdentity()
        {
            if (handle == null || handle.IsInvalid || handle.IsClosed)
            {
                throw new InvalidDataException("planning_live_identity_handle_invalid");
            }
            ByHandleFileInformation information;
            if (!GetFileInformationByHandle(handle, out information))
            {
                int error = Marshal.GetLastWin32Error();
                throw new Win32Exception(error, "planning_live_identity_query_failed");
            }
            bool isDirectory =
                (information.FileAttributes & FileAttributeDirectory) != 0;
            bool isReparsePoint =
                (information.FileAttributes & FileAttributeReparsePoint) != 0;
            string currentIdentity = FormatIdentity(information);
            if (
                isDirectory != IsDirectory ||
                isReparsePoint ||
                !String.Equals(currentIdentity, Identity, StringComparison.Ordinal)
            )
            {
                throw new InvalidDataException("planning_live_path_identity_invalid");
            }
            return currentIdentity;
        }

        public static string IdentityOf(SafeFileHandle existingHandle, bool directory)
        {
            if (existingHandle == null || existingHandle.IsInvalid || existingHandle.IsClosed)
            {
                throw new InvalidDataException("planning_live_identity_handle_invalid");
            }
            ByHandleFileInformation information;
            if (!GetFileInformationByHandle(existingHandle, out information))
            {
                int error = Marshal.GetLastWin32Error();
                throw new Win32Exception(error, "planning_live_identity_query_failed");
            }
            bool isDirectory = (information.FileAttributes & FileAttributeDirectory) != 0;
            bool isReparsePoint = (information.FileAttributes & FileAttributeReparsePoint) != 0;
            if (isDirectory != directory || isReparsePoint)
            {
                throw new InvalidDataException("planning_live_path_identity_invalid");
            }
            return FormatIdentity(information);
        }

        public static PlanningLivePathHandle Open(
            string path,
            bool preventDeleteOrRename,
            bool requestDeleteAccess,
            bool requestReadAccess,
            bool preventWrite)
        {
            uint shareMode = FileShareRead | FileShareWrite;
            if (preventWrite)
            {
                shareMode &= ~FileShareWrite;
            }
            if (!preventDeleteOrRename)
            {
                shareMode |= FileShareDelete;
            }
            SafeFileHandle handle = CreateFileW(
                path,
                (requestDeleteAccess ? DeleteAccess : 0) |
                    (requestReadAccess ? GenericRead : 0),
                shareMode,
                IntPtr.Zero,
                OpenExisting,
                FileFlagOpenReparsePoint | FileFlagBackupSemantics,
                IntPtr.Zero);
            if (handle == null || handle.IsInvalid)
            {
                int error = Marshal.GetLastWin32Error();
                if (handle != null)
                {
                    handle.Dispose();
                }
                throw new Win32Exception(error, "planning_live_identity_open_failed");
            }
            ByHandleFileInformation information;
            if (!GetFileInformationByHandle(handle, out information))
            {
                int error = Marshal.GetLastWin32Error();
                handle.Dispose();
                throw new Win32Exception(error, "planning_live_identity_query_failed");
            }
            return new PlanningLivePathHandle(handle, information);
        }

        public string ReadUtf8Text(int maximumBytes)
        {
            long size;
            if (maximumBytes < 0 || !GetFileSizeEx(handle, out size) || size < 0 || size > maximumBytes)
            {
                throw new InvalidDataException("planning_live_handle_read_size_invalid");
            }
            long position;
            if (!SetFilePointerEx(handle, 0, out position, 0) || position != 0)
            {
                int error = Marshal.GetLastWin32Error();
                throw new Win32Exception(error, "planning_live_handle_seek_failed");
            }
            byte[] bytes = new byte[(int)size];
            uint bytesRead;
            if (!ReadFile(handle, bytes, (uint)bytes.Length, out bytesRead, IntPtr.Zero) || bytesRead != bytes.Length)
            {
                int error = Marshal.GetLastWin32Error();
                throw new Win32Exception(error, "planning_live_handle_read_failed");
            }
            return new UTF8Encoding(false, true).GetString(bytes);
        }

        public void RequestDelete()
        {
            FileDispositionInformation disposition = new FileDispositionInformation();
            disposition.DeleteFile = true;
            if (!SetFileInformationByHandle(
                handle,
                4,
                ref disposition,
                (uint)Marshal.SizeOf(typeof(FileDispositionInformation))))
            {
                int error = Marshal.GetLastWin32Error();
                throw new Win32Exception(error, "planning_live_handle_delete_failed");
            }
        }

        public void Dispose()
        {
            handle.Dispose();
        }
    }
}
'@
    Add-Type -TypeDefinition $source -Language CSharp -ErrorAction Stop | Out-Null
}

function Open-PlanningLivePathHandle {
    param(
        [Parameter(Mandatory = $true)][string]$LiteralPath,
        [Parameter(Mandatory = $true)][bool]$Directory,
        [Parameter(Mandatory = $true)][bool]$PreventDeleteOrRename,
        [bool]$DeleteAccess = $false,
        [bool]$ReadAccess = $false,
        [bool]$PreventWrite = $false
    )
    Initialize-PlanningLivePathIdentityType
    $handle = [EduAGent.PlanningLivePathHandle]::Open($LiteralPath, $PreventDeleteOrRename, $DeleteAccess, $ReadAccess, $PreventWrite)
    if ($handle.IsDirectory -ne $Directory -or $handle.IsReparsePoint) {
        $handle.Dispose()
        throw 'planning_live_path_identity_invalid'
    }
    return $handle
}

function Get-PlanningLivePathIdentity {
    param(
        [Parameter(Mandatory = $true)][string]$LiteralPath,
        [Parameter(Mandatory = $true)][bool]$Directory
    )
    $handle = Open-PlanningLivePathHandle -LiteralPath $LiteralPath -Directory $Directory -PreventDeleteOrRename $false
    try {
        return $handle.Identity
    }
    finally {
        $handle.Dispose()
    }
}

function Get-PlanningLiveStreamIdentity {
    param(
        [Parameter(Mandatory = $true)][System.IO.FileStream]$Stream,
        [Parameter(Mandatory = $true)][bool]$Directory
    )
    Initialize-PlanningLivePathIdentityType
    return [EduAGent.PlanningLivePathHandle]::IdentityOf(
        $Stream.SafeFileHandle,
        $Directory
    )
}

function Assert-PlanningLivePinnedDirectory {
    param(
        [Parameter(Mandatory = $true)][object]$Handle,
        [Parameter(Mandatory = $true)][string]$LiteralPath,
        [Parameter(Mandatory = $true)][string]$ExpectedParent,
        [Parameter(Mandatory = $true)][string]$ExpectedLeaf,
        [Parameter(Mandatory = $true)][string]$ExpectedIdentity
    )
    if ($null -eq $Handle -or [string]::IsNullOrWhiteSpace($ExpectedIdentity)) {
        throw 'planning_live_session_path_identity_invalid'
    }
    $resolvedParent = Assert-ExistingLocalPath -LiteralPath $ExpectedParent -Directory $true
    $resolved = Assert-ExistingLocalPath -LiteralPath $LiteralPath -Directory $true
    $currentHandleIdentity = $Handle.GetCurrentIdentity()
    $pathIdentity = Get-PlanningLivePathIdentity -LiteralPath $resolved -Directory $true
    if (
        $Handle.Identity -cne $ExpectedIdentity -or
        $currentHandleIdentity -cne $ExpectedIdentity -or
        $pathIdentity -cne $ExpectedIdentity -or
        ([System.IO.Directory]::GetParent($resolved).FullName -cne $resolvedParent) -or
        ([System.IO.Path]::GetFileName($resolved) -cne $ExpectedLeaf) -or
        (Test-ReparsePoint -LiteralPath $resolved)
    ) {
        throw 'planning_live_session_path_identity_changed'
    }
    return $resolved
}

function Assert-PlanningLiveSessionPins {
    param([Parameter(Mandatory = $true)][psobject]$Pins)
    [void](Assert-PlanningLivePinnedDirectory -Handle $Pins.RootHandle -LiteralPath $Pins.RootPath -ExpectedParent $Pins.RootParent -ExpectedLeaf $Pins.RootLeaf -ExpectedIdentity $Pins.RootIdentity)
    [void](Assert-PlanningLivePinnedDirectory -Handle $Pins.DatabaseHandle -LiteralPath $Pins.DatabasePath -ExpectedParent $Pins.RootPath -ExpectedLeaf 'database' -ExpectedIdentity $Pins.DatabaseIdentity)
    [void](Assert-PlanningLivePinnedDirectory -Handle $Pins.AuditHandle -LiteralPath $Pins.AuditPath -ExpectedParent $Pins.RootPath -ExpectedLeaf 'audit' -ExpectedIdentity $Pins.AuditIdentity)
    # Revalidate the root after both children so one assertion covers the exact
    # path-to-handle relationship for the complete session hierarchy.
    [void](Assert-PlanningLivePinnedDirectory -Handle $Pins.RootHandle -LiteralPath $Pins.RootPath -ExpectedParent $Pins.RootParent -ExpectedLeaf $Pins.RootLeaf -ExpectedIdentity $Pins.RootIdentity)
}

function Open-PlanningLiveSessionPins {
    param(
        [Parameter(Mandatory = $true)][string]$RootPath,
        [Parameter(Mandatory = $true)][string]$RootParent,
        [Parameter(Mandatory = $true)][string]$RootLeaf,
        [Parameter(Mandatory = $true)][string]$DatabasePath,
        [Parameter(Mandatory = $true)][string]$AuditPath,
        [AllowEmptyString()][string]$ExpectedRootIdentity = '',
        [AllowEmptyString()][string]$ExpectedDatabaseIdentity = '',
        [AllowEmptyString()][string]$ExpectedAuditIdentity = ''
    )
    $rootHandle = $null
    $databaseHandle = $null
    $auditHandle = $null
    try {
        $resolvedRoot = Assert-ExistingLocalPath -LiteralPath $RootPath -Directory $true
        $resolvedDatabase = Assert-ExistingLocalPath -LiteralPath $DatabasePath -Directory $true
        $resolvedAudit = Assert-ExistingLocalPath -LiteralPath $AuditPath -Directory $true
        # A metadata-only CreateFile handle with desiredAccess=0 does not
        # participate in Windows share-delete enforcement.  Request read access
        # so omitting FILE_SHARE_DELETE actually freezes each directory name.
        $rootHandle = Open-PlanningLivePathHandle -LiteralPath $resolvedRoot -Directory $true -PreventDeleteOrRename $true -ReadAccess $true
        $databaseHandle = Open-PlanningLivePathHandle -LiteralPath $resolvedDatabase -Directory $true -PreventDeleteOrRename $true -ReadAccess $true
        $auditHandle = Open-PlanningLivePathHandle -LiteralPath $resolvedAudit -Directory $true -PreventDeleteOrRename $true -ReadAccess $true
        if (
            (-not [string]::IsNullOrWhiteSpace($ExpectedRootIdentity) -and $rootHandle.Identity -cne $ExpectedRootIdentity) -or
            (-not [string]::IsNullOrWhiteSpace($ExpectedDatabaseIdentity) -and $databaseHandle.Identity -cne $ExpectedDatabaseIdentity) -or
            (-not [string]::IsNullOrWhiteSpace($ExpectedAuditIdentity) -and $auditHandle.Identity -cne $ExpectedAuditIdentity)
        ) {
            throw 'planning_live_session_path_identity_changed'
        }
        $pins = [pscustomobject]@{
            RootHandle = $rootHandle
            DatabaseHandle = $databaseHandle
            AuditHandle = $auditHandle
            RootPath = $resolvedRoot
            RootParent = (Assert-ExistingLocalPath -LiteralPath $RootParent -Directory $true)
            RootLeaf = $RootLeaf
            DatabasePath = $resolvedDatabase
            AuditPath = $resolvedAudit
            RootIdentity = [string]$rootHandle.Identity
            DatabaseIdentity = [string]$databaseHandle.Identity
            AuditIdentity = [string]$auditHandle.Identity
        }
        Assert-PlanningLiveSessionPins -Pins $pins
        return $pins
    }
    catch {
        if ($null -ne $auditHandle) {
            $auditHandle.Dispose()
        }
        if ($null -ne $databaseHandle) {
            $databaseHandle.Dispose()
        }
        if ($null -ne $rootHandle) {
            $rootHandle.Dispose()
        }
        throw 'planning_live_session_path_pin_failed'
    }
}

function Close-PlanningLiveSessionPins {
    param([Parameter(Mandatory = $true)][psobject]$Pins)
    $disposeFailed = $false
    foreach ($propertyName in @('AuditHandle', 'DatabaseHandle', 'RootHandle')) {
        $handle = $Pins.$propertyName
        if ($null -ne $handle) {
            try {
                $handle.Dispose()
                $Pins.$propertyName = $null
            }
            catch {
                $disposeFailed = $true
            }
        }
    }
    if ($disposeFailed) {
        throw 'planning_live_session_path_pin_release_failed'
    }
}

function Test-PlanningLiveByteArrayEqual {
    param(
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][byte[]]$Left,
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][byte[]]$Right
    )
    if ($Left.Length -ne $Right.Length) {
        return $false
    }
    for ($index = 0; $index -lt $Left.Length; $index += 1) {
        if ($Left[$index] -ne $Right[$index]) {
            return $false
        }
    }
    return $true
}

function Test-PlanningLiveStrictBytePrefix {
    param(
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][byte[]]$Candidate,
        [Parameter(Mandatory = $true)][byte[]]$Expected
    )
    if ($Candidate.Length -ge $Expected.Length) {
        return $false
    }
    for ($index = 0; $index -lt $Candidate.Length; $index += 1) {
        if ($Candidate[$index] -ne $Expected[$index]) {
            return $false
        }
    }
    return $true
}

function Assert-StrictSessionDirectoryLayout {
    param(
        [Parameter(Mandatory = $true)][string]$LiteralPath,
        [Parameter(Mandatory = $true)][string]$ExpectedParent,
        [Parameter(Mandatory = $true)][string]$ExpectedLeaf,
        [Parameter(Mandatory = $true)][string]$ExpectedFixtureLeaf,
        [Parameter(Mandatory = $true)][string]$ExpectedTemporaryFixtureLeaf,
        [Parameter(Mandatory = $true)][string]$ExpectedOwnership,
        [Parameter(Mandatory = $true)]
        [ValidateSet('Exact', 'Absent', 'ExactOrPartialCreating')]
        [string]$OwnerMode
    )
    $resolvedParent = Assert-ExistingLocalPath -LiteralPath $ExpectedParent -Directory $true
    $resolved = Assert-ExistingLocalPath -LiteralPath $LiteralPath -Directory $true
    Assert-NoReparseTree -LiteralRoot $resolved
    if (
        ([System.IO.Directory]::GetParent($resolved).FullName -cne $resolvedParent) -or
        ([System.IO.Path]::GetFileName($resolved) -cne $ExpectedLeaf) -or
        ([System.IO.Path]::GetFileName($ExpectedFixtureLeaf) -cne $ExpectedFixtureLeaf) -or
        ([System.IO.Path]::GetFileName($ExpectedTemporaryFixtureLeaf) -cne $ExpectedTemporaryFixtureLeaf)
    ) {
        throw 'planning_live_session_layout_invalid'
    }
    if (
        $OwnerMode -eq 'ExactOrPartialCreating' -and
        ($ExpectedLeaf.Length -le '.creating'.Length -or -not $ExpectedLeaf.StartsWith('.') -or -not $ExpectedLeaf.EndsWith('.creating'))
    ) {
        throw 'planning_live_partial_owner_scope_invalid'
    }

    $identities = @{}
    $allowedRootLeaves = @('.planning-live-owner', 'database', 'audit')
    foreach ($entry in [System.IO.Directory]::EnumerateFileSystemEntries($resolved)) {
        $leaf = [System.IO.Path]::GetFileName($entry)
        $item = Get-Item -LiteralPath $entry -Force
        if ($allowedRootLeaves -cnotcontains $leaf -or (Test-ReparsePoint -LiteralPath $item.FullName)) {
            throw 'planning_live_session_layout_invalid'
        }
        $expectedDirectory = $leaf -cne '.planning-live-owner'
        if ($item.PSIsContainer -ne $expectedDirectory) {
            throw 'planning_live_session_layout_invalid'
        }
        $identities[$item.FullName] = Get-PlanningLivePathIdentity -LiteralPath $item.FullName -Directory $expectedDirectory
    }

    $ownerPath = Join-Path $resolved '.planning-live-owner'
    $ownerPresent = Test-Path -LiteralPath $ownerPath
    $ownerState = 'absent'
    if ($ownerPresent) {
        $ownerItem = Get-Item -LiteralPath $ownerPath -Force
        if ($ownerItem.PSIsContainer -or (Test-ReparsePoint -LiteralPath $ownerItem.FullName)) {
            throw 'planning_live_session_ownership_invalid'
        }
        $actualOwnerBytes = [System.IO.File]::ReadAllBytes($ownerItem.FullName)
        $expectedOwnerBytes = [System.Text.Encoding]::UTF8.GetBytes($ExpectedOwnership)
        if (Test-PlanningLiveByteArrayEqual -Left $actualOwnerBytes -Right $expectedOwnerBytes) {
            $ownerState = 'exact'
        }
        elseif (
            $OwnerMode -eq 'ExactOrPartialCreating' -and
            (Test-PlanningLiveStrictBytePrefix -Candidate $actualOwnerBytes -Expected $expectedOwnerBytes)
        ) {
            $ownerState = 'partial'
        }
        else {
            throw 'planning_live_session_ownership_invalid'
        }
    }
    if (
        ($OwnerMode -eq 'Absent' -and $ownerPresent) -or
        ($OwnerMode -ne 'Absent' -and -not $ownerPresent) -or
        ($OwnerMode -eq 'Exact' -and $ownerState -cne 'exact')
    ) {
        throw 'planning_live_session_ownership_invalid'
    }

    $databasePath = Join-Path $resolved 'database'
    if (Test-Path -LiteralPath $databasePath) {
        $resolvedDatabase = Assert-ExistingLocalPath -LiteralPath $databasePath -Directory $true
        if ([System.IO.Directory]::GetParent($resolvedDatabase).FullName -cne $resolved) {
            throw 'planning_live_session_layout_invalid'
        }
        $allowedDatabaseLeaves = @(
            'runtime.sqlite3',
            'runtime.sqlite3-journal',
            'runtime.sqlite3-wal',
            'runtime.sqlite3-shm'
        )
        foreach ($entry in [System.IO.Directory]::EnumerateFileSystemEntries($resolvedDatabase)) {
            $leaf = [System.IO.Path]::GetFileName($entry)
            $item = Get-Item -LiteralPath $entry -Force
            if (
                $allowedDatabaseLeaves -cnotcontains $leaf -or
                $item.PSIsContainer -or
                (Test-ReparsePoint -LiteralPath $item.FullName)
            ) {
                throw 'planning_live_session_layout_invalid'
            }
            $identities[$item.FullName] = Get-PlanningLivePathIdentity -LiteralPath $item.FullName -Directory $false
        }
    }

    $auditPath = Join-Path $resolved 'audit'
    if (Test-Path -LiteralPath $auditPath) {
        $resolvedAudit = Assert-ExistingLocalPath -LiteralPath $auditPath -Directory $true
        if ([System.IO.Directory]::GetParent($resolvedAudit).FullName -cne $resolved) {
            throw 'planning_live_session_layout_invalid'
        }
        $allowedAuditLeaves = @($ExpectedFixtureLeaf, $ExpectedTemporaryFixtureLeaf)
        foreach ($entry in [System.IO.Directory]::EnumerateFileSystemEntries($resolvedAudit)) {
            $leaf = [System.IO.Path]::GetFileName($entry)
            $item = Get-Item -LiteralPath $entry -Force
            if (
                $allowedAuditLeaves -cnotcontains $leaf -or
                $item.PSIsContainer -or
                (Test-ReparsePoint -LiteralPath $item.FullName)
            ) {
                throw 'planning_live_session_layout_invalid'
            }
            $identities[$item.FullName] = Get-PlanningLivePathIdentity -LiteralPath $item.FullName -Directory $false
        }
    }
    Assert-NoReparseTree -LiteralRoot $resolved
    return [pscustomobject]@{
        ResolvedRoot = $resolved
        RootIdentity = Get-PlanningLivePathIdentity -LiteralPath $resolved -Directory $true
        OwnerPath = $ownerPath
        OwnerState = $ownerState
        Identities = $identities
    }
}

function Assert-StrictSessionMutationScope {
    param(
        [Parameter(Mandatory = $true)][psobject]$Scope,
        [Parameter(Mandatory = $true)]
        [ValidateSet('Exact', 'Absent', 'ExactOrPartialCreating')]
        [string]$OwnerMode
    )
    [void](Assert-HeldAttemptLock -Stream $Scope.AttemptLockStream -LiteralPath $Scope.AttemptLockPath -ExpectedParent $Scope.AttemptLockParent -ExpectedLeaf $Scope.AttemptLockLeaf -ExpectedOwnershipPrefix $Scope.ExpectedOwnershipPrefix -ExpectedOwnership $Scope.ExpectedOwnership)
    $resolvedParent = Assert-ExistingLocalPath -LiteralPath $Scope.ExpectedParent -Directory $true
    if ((Get-PlanningLivePathIdentity -LiteralPath $resolvedParent -Directory $true) -cne $Scope.ParentIdentity) {
        throw 'planning_live_cleanup_parent_identity_changed'
    }
    $layout = Assert-StrictSessionDirectoryLayout -LiteralPath $Scope.LiteralPath -ExpectedParent $Scope.ExpectedParent -ExpectedLeaf $Scope.ExpectedLeaf -ExpectedFixtureLeaf $Scope.ExpectedFixtureLeaf -ExpectedTemporaryFixtureLeaf $Scope.ExpectedTemporaryFixtureLeaf -ExpectedOwnership $Scope.ExpectedOwnership -OwnerMode $OwnerMode
    if ($layout.RootIdentity -cne $Scope.RootIdentity) {
        throw 'planning_live_cleanup_root_identity_changed'
    }
    [void](Assert-HeldAttemptLock -Stream $Scope.AttemptLockStream -LiteralPath $Scope.AttemptLockPath -ExpectedParent $Scope.AttemptLockParent -ExpectedLeaf $Scope.AttemptLockLeaf -ExpectedOwnershipPrefix $Scope.ExpectedOwnershipPrefix -ExpectedOwnership $Scope.ExpectedOwnership)
    return $layout
}

function Remove-StrictSessionDirectory {
    param(
        [Parameter(Mandatory = $true)][string]$LiteralPath,
        [Parameter(Mandatory = $true)][string]$ExpectedParent,
        [Parameter(Mandatory = $true)][string]$ExpectedLeaf,
        [Parameter(Mandatory = $true)][string]$ExpectedFixtureLeaf,
        [Parameter(Mandatory = $true)][string]$ExpectedTemporaryFixtureLeaf,
        [Parameter(Mandatory = $true)][System.IO.FileStream]$AttemptLockStream,
        [Parameter(Mandatory = $true)][string]$AttemptLockPath,
        [Parameter(Mandatory = $true)][string]$AttemptLockParent,
        [Parameter(Mandatory = $true)][string]$AttemptLockLeaf,
        [Parameter(Mandatory = $true)][string]$ExpectedOwnershipPrefix,
        [Parameter(Mandatory = $true)][string]$ExpectedOwnership,
        [AllowEmptyString()][string]$ExpectedRootIdentity = '',
        [AllowEmptyString()][string]$ExpectedDatabaseIdentity = '',
        [AllowEmptyString()][string]$ExpectedAuditIdentity = '',
        [Parameter(Mandatory = $true)]
        [ValidateSet('Exact', 'Absent', 'ExactOrPartialCreating')]
        [string]$OwnerMode
    )
    if (-not (Test-Path -LiteralPath $LiteralPath)) {
        return $true
    }
    $parentPin = $null
    $rootPin = $null
    try {
        [void](Assert-HeldAttemptLock -Stream $AttemptLockStream -LiteralPath $AttemptLockPath -ExpectedParent $AttemptLockParent -ExpectedLeaf $AttemptLockLeaf -ExpectedOwnershipPrefix $ExpectedOwnershipPrefix -ExpectedOwnership $ExpectedOwnership)
        $resolvedParent = Assert-ExistingLocalPath -LiteralPath $ExpectedParent -Directory $true
        $resolvedRoot = Assert-ExistingLocalPath -LiteralPath $LiteralPath -Directory $true
        $parentPin = Open-PlanningLivePathHandle -LiteralPath $resolvedParent -Directory $true -PreventDeleteOrRename $true
        $rootPin = Open-PlanningLivePathHandle -LiteralPath $resolvedRoot -Directory $true -PreventDeleteOrRename $true -DeleteAccess $true
        if (-not [string]::IsNullOrWhiteSpace($ExpectedRootIdentity) -and $rootPin.Identity -cne $ExpectedRootIdentity) {
            throw 'planning_live_cleanup_root_identity_changed'
        }
        $scope = [pscustomobject]@{
            LiteralPath = $resolvedRoot
            ExpectedParent = $resolvedParent
            ExpectedLeaf = $ExpectedLeaf
            ExpectedFixtureLeaf = $ExpectedFixtureLeaf
            ExpectedTemporaryFixtureLeaf = $ExpectedTemporaryFixtureLeaf
            ExpectedOwnership = $ExpectedOwnership
            ExpectedOwnershipPrefix = $ExpectedOwnershipPrefix
            ParentIdentity = $parentPin.Identity
            RootIdentity = $rootPin.Identity
            AttemptLockStream = $AttemptLockStream
            AttemptLockPath = $AttemptLockPath
            AttemptLockParent = $AttemptLockParent
            AttemptLockLeaf = $AttemptLockLeaf
        }
        $layout = Assert-StrictSessionMutationScope -Scope $scope -OwnerMode $OwnerMode
        $initialIdentities = @{}
        foreach ($identityPath in $layout.Identities.Keys) {
            $initialIdentities[[string]$identityPath] = [string]$layout.Identities[$identityPath]
        }

        $databasePath = Join-Path $resolvedRoot 'database'
        $auditPath = Join-Path $resolvedRoot 'audit'
        if (
            (-not [string]::IsNullOrWhiteSpace($ExpectedDatabaseIdentity) -and (
                -not $initialIdentities.ContainsKey($databasePath) -or
                ([string]$initialIdentities[$databasePath]) -cne $ExpectedDatabaseIdentity
            )) -or
            (-not [string]::IsNullOrWhiteSpace($ExpectedAuditIdentity) -and (
                -not $initialIdentities.ContainsKey($auditPath) -or
                ([string]$initialIdentities[$auditPath]) -cne $ExpectedAuditIdentity
            ))
        ) {
            throw 'planning_live_cleanup_leaf_identity_changed'
        }
        $filePaths = @(
            (Join-Path $databasePath 'runtime.sqlite3'),
            (Join-Path $databasePath 'runtime.sqlite3-journal'),
            (Join-Path $databasePath 'runtime.sqlite3-wal'),
            (Join-Path $databasePath 'runtime.sqlite3-shm'),
            (Join-Path $auditPath $ExpectedFixtureLeaf),
            (Join-Path $auditPath $ExpectedTemporaryFixtureLeaf)
        )
        $currentOwnerMode = $OwnerMode
        foreach ($filePath in $filePaths) {
            $currentLayout = Assert-StrictSessionMutationScope -Scope $scope -OwnerMode $currentOwnerMode
            if (Test-Path -LiteralPath $filePath) {
                if (
                    -not $initialIdentities.ContainsKey($filePath) -or
                    -not $currentLayout.Identities.ContainsKey($filePath) -or
                    ([string]$currentLayout.Identities[$filePath] -cne [string]$initialIdentities[$filePath])
                ) {
                    throw 'planning_live_cleanup_leaf_identity_changed'
                }
                $leafPin = $null
                try {
                    $leafPin = Open-PlanningLivePathHandle -LiteralPath $filePath -Directory $false -PreventDeleteOrRename $true -DeleteAccess $true
                    if ($leafPin.Identity -cne [string]$initialIdentities[$filePath]) {
                        throw 'planning_live_cleanup_leaf_identity_changed'
                    }
                    $leafPin.RequestDelete()
                }
                finally {
                    if ($null -ne $leafPin) {
                        $leafPin.Dispose()
                    }
                }
                [void](Assert-StrictSessionMutationScope -Scope $scope -OwnerMode $currentOwnerMode)
            }
        }

        foreach ($directoryPath in @($databasePath, $auditPath)) {
            $currentLayout = Assert-StrictSessionMutationScope -Scope $scope -OwnerMode $currentOwnerMode
            if (Test-Path -LiteralPath $directoryPath) {
                if (
                    -not $initialIdentities.ContainsKey($directoryPath) -or
                    -not $currentLayout.Identities.ContainsKey($directoryPath) -or
                    ([string]$currentLayout.Identities[$directoryPath] -cne [string]$initialIdentities[$directoryPath]) -or
                    ([System.IO.Directory]::EnumerateFileSystemEntries($directoryPath) | Select-Object -First 1)
                ) {
                    throw 'planning_live_cleanup_leaf_identity_changed'
                }
                $directoryPin = $null
                try {
                    $directoryPin = Open-PlanningLivePathHandle -LiteralPath $directoryPath -Directory $true -PreventDeleteOrRename $true -DeleteAccess $true
                    if ($directoryPin.Identity -cne [string]$initialIdentities[$directoryPath]) {
                        throw 'planning_live_cleanup_leaf_identity_changed'
                    }
                    $directoryPin.RequestDelete()
                }
                finally {
                    if ($null -ne $directoryPin) {
                        $directoryPin.Dispose()
                    }
                }
                [void](Assert-StrictSessionMutationScope -Scope $scope -OwnerMode $currentOwnerMode)
            }
        }

        if ($currentOwnerMode -ne 'Absent') {
            $currentLayout = Assert-StrictSessionMutationScope -Scope $scope -OwnerMode $currentOwnerMode
            $ownerPath = Join-Path $resolvedRoot '.planning-live-owner'
            if (
                -not $initialIdentities.ContainsKey($ownerPath) -or
                -not $currentLayout.Identities.ContainsKey($ownerPath) -or
                ([string]$currentLayout.Identities[$ownerPath] -cne [string]$initialIdentities[$ownerPath])
            ) {
                throw 'planning_live_cleanup_leaf_identity_changed'
            }
            $ownerPin = $null
            try {
                $ownerPin = Open-PlanningLivePathHandle -LiteralPath $ownerPath -Directory $false -PreventDeleteOrRename $true -DeleteAccess $true
                if ($ownerPin.Identity -cne [string]$initialIdentities[$ownerPath]) {
                    throw 'planning_live_cleanup_leaf_identity_changed'
                }
                $ownerPin.RequestDelete()
            }
            finally {
                if ($null -ne $ownerPin) {
                    $ownerPin.Dispose()
                }
            }
            $currentOwnerMode = 'Absent'
            [void](Assert-StrictSessionMutationScope -Scope $scope -OwnerMode $currentOwnerMode)
        }

        $finalLayout = Assert-StrictSessionMutationScope -Scope $scope -OwnerMode 'Absent'
        if ([System.IO.Directory]::EnumerateFileSystemEntries($finalLayout.ResolvedRoot) | Select-Object -First 1) {
            throw 'planning_live_cleanup_root_not_empty'
        }
        [void](Assert-HeldAttemptLock -Stream $AttemptLockStream -LiteralPath $AttemptLockPath -ExpectedParent $AttemptLockParent -ExpectedLeaf $AttemptLockLeaf -ExpectedOwnershipPrefix $ExpectedOwnershipPrefix -ExpectedOwnership $ExpectedOwnership)
        if (
            (Get-PlanningLivePathIdentity -LiteralPath $resolvedParent -Directory $true) -cne $scope.ParentIdentity -or
            $rootPin.Identity -cne $scope.RootIdentity -or
            (Test-ReparsePoint -LiteralPath $resolvedRoot)
        ) {
            throw 'planning_live_cleanup_root_identity_changed'
        }
        $rootPin.RequestDelete()
        $rootPin.Dispose()
        $rootPin = $null
        [void](Assert-HeldAttemptLock -Stream $AttemptLockStream -LiteralPath $AttemptLockPath -ExpectedParent $AttemptLockParent -ExpectedLeaf $AttemptLockLeaf -ExpectedOwnershipPrefix $ExpectedOwnershipPrefix -ExpectedOwnership $ExpectedOwnership)
        if (
            (Get-PlanningLivePathIdentity -LiteralPath $resolvedParent -Directory $true) -cne $scope.ParentIdentity -or
            (Test-Path -LiteralPath $resolvedRoot)
        ) {
            throw 'planning_live_cleanup_completion_invalid'
        }
        return $true
    }
    catch {
        return $false
    }
    finally {
        if ($null -ne $rootPin) {
            $rootPin.Dispose()
        }
        if ($null -ne $parentPin) {
            $parentPin.Dispose()
        }
    }
}

function Remove-OwnedSessionDirectory {
    param(
        [Parameter(Mandatory = $true)][string]$LiteralPath,
        [Parameter(Mandatory = $true)][string]$ExpectedParent,
        [Parameter(Mandatory = $true)][string]$ExpectedLeaf,
        [Parameter(Mandatory = $true)][string]$ExpectedFixtureLeaf,
        [Parameter(Mandatory = $true)][string]$ExpectedTemporaryFixtureLeaf,
        [Parameter(Mandatory = $true)][System.IO.FileStream]$AttemptLockStream,
        [Parameter(Mandatory = $true)][string]$AttemptLockPath,
        [Parameter(Mandatory = $true)][string]$AttemptLockParent,
        [Parameter(Mandatory = $true)][string]$AttemptLockLeaf,
        [Parameter(Mandatory = $true)][string]$ExpectedOwnershipPrefix,
        [Parameter(Mandatory = $true)][string]$ExpectedOwnership,
        [AllowEmptyString()][string]$ExpectedRootIdentity = '',
        [AllowEmptyString()][string]$ExpectedDatabaseIdentity = '',
        [AllowEmptyString()][string]$ExpectedAuditIdentity = ''
    )
    return (Remove-StrictSessionDirectory -LiteralPath $LiteralPath -ExpectedParent $ExpectedParent -ExpectedLeaf $ExpectedLeaf -ExpectedFixtureLeaf $ExpectedFixtureLeaf -ExpectedTemporaryFixtureLeaf $ExpectedTemporaryFixtureLeaf -AttemptLockStream $AttemptLockStream -AttemptLockPath $AttemptLockPath -AttemptLockParent $AttemptLockParent -AttemptLockLeaf $AttemptLockLeaf -ExpectedOwnershipPrefix $ExpectedOwnershipPrefix -ExpectedOwnership $ExpectedOwnership -ExpectedRootIdentity $ExpectedRootIdentity -ExpectedDatabaseIdentity $ExpectedDatabaseIdentity -ExpectedAuditIdentity $ExpectedAuditIdentity -OwnerMode 'Exact')
}

function Remove-PartialOwnedCreatingDirectory {
    param(
        [Parameter(Mandatory = $true)][string]$LiteralPath,
        [Parameter(Mandatory = $true)][string]$ExpectedParent,
        [Parameter(Mandatory = $true)][string]$ExpectedLeaf,
        [Parameter(Mandatory = $true)][string]$ExpectedFixtureLeaf,
        [Parameter(Mandatory = $true)][string]$ExpectedTemporaryFixtureLeaf,
        [Parameter(Mandatory = $true)][System.IO.FileStream]$AttemptLockStream,
        [Parameter(Mandatory = $true)][string]$AttemptLockPath,
        [Parameter(Mandatory = $true)][string]$AttemptLockParent,
        [Parameter(Mandatory = $true)][string]$AttemptLockLeaf,
        [Parameter(Mandatory = $true)][string]$ExpectedOwnershipPrefix,
        [Parameter(Mandatory = $true)][string]$ExpectedOwnership,
        [AllowEmptyString()][string]$ExpectedRootIdentity = '',
        [AllowEmptyString()][string]$ExpectedDatabaseIdentity = '',
        [AllowEmptyString()][string]$ExpectedAuditIdentity = ''
    )
    return (Remove-StrictSessionDirectory -LiteralPath $LiteralPath -ExpectedParent $ExpectedParent -ExpectedLeaf $ExpectedLeaf -ExpectedFixtureLeaf $ExpectedFixtureLeaf -ExpectedTemporaryFixtureLeaf $ExpectedTemporaryFixtureLeaf -AttemptLockStream $AttemptLockStream -AttemptLockPath $AttemptLockPath -AttemptLockParent $AttemptLockParent -AttemptLockLeaf $AttemptLockLeaf -ExpectedOwnershipPrefix $ExpectedOwnershipPrefix -ExpectedOwnership $ExpectedOwnership -ExpectedRootIdentity $ExpectedRootIdentity -ExpectedDatabaseIdentity $ExpectedDatabaseIdentity -ExpectedAuditIdentity $ExpectedAuditIdentity -OwnerMode 'ExactOrPartialCreating')
}

function Assert-ResidualSessionDirectoryLayout {
    param(
        [Parameter(Mandatory = $true)][string]$LiteralPath,
        [Parameter(Mandatory = $true)][string]$ExpectedParent,
        [Parameter(Mandatory = $true)][string]$ExpectedLeaf,
        [Parameter(Mandatory = $true)][string]$ExpectedFixtureLeaf,
        [Parameter(Mandatory = $true)][string]$ExpectedTemporaryFixtureLeaf
    )
    $resolvedParent = Assert-ExistingLocalPath -LiteralPath $ExpectedParent -Directory $true
    $resolved = Assert-ExistingLocalPath -LiteralPath $LiteralPath -Directory $true
    Assert-NoReparseTree -LiteralRoot $resolved
    if (
        ([System.IO.Directory]::GetParent($resolved).FullName -cne $resolvedParent) -or
        ([System.IO.Path]::GetFileName($resolved) -cne $ExpectedLeaf) -or
        (Test-Path -LiteralPath (Join-Path $resolved '.planning-live-owner'))
    ) {
        throw 'planning_live_residual_session_invalid'
    }

    $rootEntries = @([System.IO.Directory]::EnumerateFileSystemEntries($resolved))
    foreach ($entry in $rootEntries) {
        $leaf = [System.IO.Path]::GetFileName($entry)
        $item = Get-Item -LiteralPath $entry -Force
        if (
            ($leaf -cne 'database' -and $leaf -cne 'audit') -or
            -not $item.PSIsContainer -or
            (Test-ReparsePoint -LiteralPath $item.FullName)
        ) {
            throw 'planning_live_residual_session_invalid'
        }
    }

    $database = Join-Path $resolved 'database'
    if (Test-Path -LiteralPath $database) {
        $resolvedDatabase = Assert-ExistingLocalPath -LiteralPath $database -Directory $true
        if ([System.IO.Directory]::GetParent($resolvedDatabase).FullName -cne $resolved) {
            throw 'planning_live_residual_session_invalid'
        }
        $allowedDatabaseLeaves = @(
            'runtime.sqlite3',
            'runtime.sqlite3-journal',
            'runtime.sqlite3-wal',
            'runtime.sqlite3-shm'
        )
        foreach ($entry in [System.IO.Directory]::EnumerateFileSystemEntries($resolvedDatabase)) {
            $leaf = [System.IO.Path]::GetFileName($entry)
            $item = Get-Item -LiteralPath $entry -Force
            if (
                $allowedDatabaseLeaves -cnotcontains $leaf -or
                $item.PSIsContainer -or
                (Test-ReparsePoint -LiteralPath $item.FullName)
            ) {
                throw 'planning_live_residual_session_invalid'
            }
        }
    }

    $audit = Join-Path $resolved 'audit'
    if (Test-Path -LiteralPath $audit) {
        $resolvedAudit = Assert-ExistingLocalPath -LiteralPath $audit -Directory $true
        if ([System.IO.Directory]::GetParent($resolvedAudit).FullName -cne $resolved) {
            throw 'planning_live_residual_session_invalid'
        }
        $allowedAuditLeaves = @($ExpectedFixtureLeaf, $ExpectedTemporaryFixtureLeaf)
        foreach ($entry in [System.IO.Directory]::EnumerateFileSystemEntries($resolvedAudit)) {
            $leaf = [System.IO.Path]::GetFileName($entry)
            $item = Get-Item -LiteralPath $entry -Force
            if (
                $allowedAuditLeaves -cnotcontains $leaf -or
                $item.PSIsContainer -or
                (Test-ReparsePoint -LiteralPath $item.FullName)
            ) {
                throw 'planning_live_residual_session_invalid'
            }
        }
    }
    Assert-NoReparseTree -LiteralRoot $resolved
    return $resolved
}

function Remove-LockedResidualSessionDirectory {
    param(
        [Parameter(Mandatory = $true)][string]$LiteralPath,
        [Parameter(Mandatory = $true)][string]$ExpectedParent,
        [Parameter(Mandatory = $true)][string]$ExpectedLeaf,
        [Parameter(Mandatory = $true)][string]$ExpectedFixtureLeaf,
        [Parameter(Mandatory = $true)][string]$ExpectedTemporaryFixtureLeaf,
        [Parameter(Mandatory = $true)][System.IO.FileStream]$AttemptLockStream,
        [Parameter(Mandatory = $true)][string]$AttemptLockPath,
        [Parameter(Mandatory = $true)][string]$AttemptLockParent,
        [Parameter(Mandatory = $true)][string]$AttemptLockLeaf,
        [Parameter(Mandatory = $true)][string]$ExpectedOwnershipPrefix,
        [Parameter(Mandatory = $true)][string]$ExpectedOwnership,
        [AllowEmptyString()][string]$ExpectedRootIdentity = '',
        [AllowEmptyString()][string]$ExpectedDatabaseIdentity = '',
        [AllowEmptyString()][string]$ExpectedAuditIdentity = ''
    )
    if (-not (Test-Path -LiteralPath $LiteralPath)) {
        return $true
    }
    return (Remove-StrictSessionDirectory -LiteralPath $LiteralPath -ExpectedParent $ExpectedParent -ExpectedLeaf $ExpectedLeaf -ExpectedFixtureLeaf $ExpectedFixtureLeaf -ExpectedTemporaryFixtureLeaf $ExpectedTemporaryFixtureLeaf -AttemptLockStream $AttemptLockStream -AttemptLockPath $AttemptLockPath -AttemptLockParent $AttemptLockParent -AttemptLockLeaf $AttemptLockLeaf -ExpectedOwnershipPrefix $ExpectedOwnershipPrefix -ExpectedOwnership $ExpectedOwnership -ExpectedRootIdentity $ExpectedRootIdentity -ExpectedDatabaseIdentity $ExpectedDatabaseIdentity -ExpectedAuditIdentity $ExpectedAuditIdentity -OwnerMode 'Absent')
}

function ConvertTo-WindowsCommandLineArgument {
    param([Parameter(Mandatory = $true)][AllowEmptyString()][string]$Value)
    if ($Value.IndexOf([char]0) -ge 0 -or $Value.Contains("`r") -or $Value.Contains("`n")) {
        throw 'planning_live_argument_invalid'
    }
    if ($Value.Length -gt 0 -and $Value -notmatch '[\s"]') {
        return $Value
    }
    $builder = [System.Text.StringBuilder]::new()
    [void]$builder.Append('"')
    $backslashes = 0
    foreach ($character in $Value.ToCharArray()) {
        if ($character -eq '\') {
            $backslashes += 1
            continue
        }
        if ($character -eq '"') {
            [void]$builder.Append([char]92, (($backslashes * 2) + 1))
            [void]$builder.Append('"')
            $backslashes = 0
            continue
        }
        if ($backslashes -gt 0) {
            [void]$builder.Append([char]92, $backslashes)
            $backslashes = 0
        }
        [void]$builder.Append($character)
    }
    if ($backslashes -gt 0) {
        [void]$builder.Append([char]92, ($backslashes * 2))
    }
    [void]$builder.Append('"')
    return $builder.ToString()
}

function Stop-BoundedProcessTree {
    param([Parameter(Mandatory = $true)][System.Diagnostics.Process]$Process)
    try {
        if ($Process.HasExited) {
            return $true
        }
        $taskkill = Join-Path $env:SystemRoot 'System32\taskkill.exe'
        if (Test-Path -LiteralPath $taskkill) {
            & $taskkill /PID ([string]$Process.Id) /T /F 2>$null | Out-Null
        }
        if (-not $Process.WaitForExit(10000)) {
            $Process.Kill()
            [void]$Process.WaitForExit(10000)
        }
        return $Process.HasExited
    }
    catch {
        try {
            if (-not $Process.HasExited) {
                $Process.Kill()
                [void]$Process.WaitForExit(10000)
            }
            return $Process.HasExited
        }
        catch {
            return $false
        }
    }
}

function Invoke-BoundedProcess {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [Parameter(Mandatory = $true)][string]$WorkingDirectory,
        [Parameter(Mandatory = $true)][int]$TimeoutSeconds
    )
    $startInfo = [System.Diagnostics.ProcessStartInfo]::new()
    $startInfo.FileName = $FilePath
    $startInfo.WorkingDirectory = $WorkingDirectory
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true
    $startInfo.Arguments = (($Arguments | ForEach-Object {
        ConvertTo-WindowsCommandLineArgument -Value $_
    }) -join ' ')
    $process = [System.Diagnostics.Process]::new()
    $process.StartInfo = $startInfo
    $started = $false
    try {
        if (-not $process.Start()) {
            return @{ ExitCode = -1; TimedOut = $false; Launched = $false; TerminationConfirmed = $true }
        }
        $started = $true
        # Drain and discard both streams. Provider/Payload text is never echoed or persisted.
        $process.BeginOutputReadLine()
        $process.BeginErrorReadLine()
        if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
            $terminated = Stop-BoundedProcessTree -Process $process
            return @{ ExitCode = -1; TimedOut = $true; Launched = $true; TerminationConfirmed = $terminated }
        }
        return @{ ExitCode = $process.ExitCode; TimedOut = $false; Launched = $true; TerminationConfirmed = $true }
    }
    catch {
        $terminated = if ($started) { Stop-BoundedProcessTree -Process $process } else { $true }
        return @{ ExitCode = -1; TimedOut = $false; Launched = $started; TerminationConfirmed = $terminated }
    }
    finally {
        if ($started -and -not $process.HasExited) {
            [void](Stop-BoundedProcessTree -Process $process)
        }
        $process.Dispose()
    }
}

function Invoke-BoundedPinnedSessionProcess {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [Parameter(Mandatory = $true)][string]$WorkingDirectory,
        [Parameter(Mandatory = $true)][int]$TimeoutSeconds,
        [Parameter(Mandatory = $true)][psobject]$SessionPins
    )
    try {
        Assert-PlanningLiveSessionPins -Pins $SessionPins
    }
    catch {
        return @{
            ExitCode = -1
            TimedOut = $false
            Launched = $false
            TerminationConfirmed = $false
            SessionIdentityVerified = $false
        }
    }
    $result = Invoke-BoundedProcess -FilePath $FilePath -Arguments $Arguments -WorkingDirectory $WorkingDirectory -TimeoutSeconds $TimeoutSeconds
    try {
        Assert-PlanningLiveSessionPins -Pins $SessionPins
        $result['SessionIdentityVerified'] = $true
    }
    catch {
        # The child is already bounded/terminated at this point, but an identity
        # mismatch makes the complete run untrustworthy.  Report a conservative
        # termination failure so no later child, seal, finalize, or cleanup runs.
        $result['TerminationConfirmed'] = $false
        $result['SessionIdentityVerified'] = $false
    }
    return $result
}

function Get-LiveArguments {
    param([Parameter(Mandatory = $true)][string]$Command)
    return @(
        '-I',
        $runnerPath,
        $Command,
        '--worktree', $resolvedWorktree,
        '--expected-head', $ExpectedHead.ToLowerInvariant(),
        '--expected-runner-sha256', $ExpectedRunnerSha256.ToLowerInvariant(),
        '--expected-supervisor-sha256', $ExpectedSupervisorSha256.ToLowerInvariant(),
        '--expected-python-sha256', $ExpectedPythonSha256.ToLowerInvariant(),
        '--provider-env', $resolvedProviderEnv,
        '--database', $databasePath,
        '--temporary-audit', $temporaryAuditPath,
        '--final-audit', $resolvedFinalAudit,
        '--session-id', $SessionId,
        '--input-price-cny-per-million', '1',
        '--output-price-cny-per-million', '2',
        '--context-token-limit', '1048576',
        '--approved-cost-limit-cny', '4.10'
    )
}

$resolvedWorktree = Assert-ExistingLocalPath -LiteralPath $Worktree -Directory $true
$resolvedProviderEnv = ''
if ($Mode -eq 'Run') {
    if ([string]::IsNullOrWhiteSpace($ProviderEnv)) {
        throw 'planning_live_provider_env_required'
    }
    $resolvedProviderEnv = Assert-ExistingLocalPath -LiteralPath $ProviderEnv -Directory $false
}
elseif (-not [string]::IsNullOrWhiteSpace($ProviderEnv) -and (Test-Path -LiteralPath $ProviderEnv)) {
    $resolvedProviderEnv = Assert-ExistingLocalPath -LiteralPath $ProviderEnv -Directory $false
}
$resolvedPython = Assert-ExistingLocalPath -LiteralPath $PythonExecutable -Directory $false
$runnerPath = Join-Path $resolvedWorktree 'backend\scripts\planning_only_live_acceptance.py'
$runnerPath = Assert-ExistingLocalPath -LiteralPath $runnerPath -Directory $false
$backendPath = Join-Path $resolvedWorktree 'backend'
$backendPath = Assert-ExistingLocalPath -LiteralPath $backendPath -Directory $true
$actualPythonSha = (Get-FileHash -LiteralPath $resolvedPython -Algorithm SHA256).Hash
if ($actualPythonSha -ine $ExpectedPythonSha256) {
    throw 'planning_live_python_hash_mismatch'
}
$supervisorPath = Assert-ExistingLocalPath -LiteralPath $MyInvocation.MyCommand.Path -Directory $false
$actualSupervisorSha = (Get-FileHash -LiteralPath $supervisorPath -Algorithm SHA256).Hash
if ($actualSupervisorSha -ine $ExpectedSupervisorSha256) {
    throw 'planning_live_supervisor_hash_mismatch'
}
$actualRunnerSha = (Get-FileHash -LiteralPath $runnerPath -Algorithm SHA256).Hash
if ($actualRunnerSha -ine $ExpectedRunnerSha256) {
    throw 'planning_live_runner_hash_mismatch'
}

$codexRoot = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.codex'
$codexRoot = Assert-ExistingLocalPath -LiteralPath $codexRoot -Directory $true
if (Test-ReparsePoint -LiteralPath $codexRoot) {
    throw 'planning_live_codex_root_invalid'
}
$tmpParent = Join-Path $codexRoot 'tmp'
$tmpParent = Assert-ExistingLocalPath -LiteralPath $tmpParent -Directory $true
$auditParent = Join-Path $codexRoot 'audits'
$auditParent = Assert-ExistingLocalPath -LiteralPath $auditParent -Directory $true

$sessionRoot = Join-Path $tmpParent $SessionId
$sessionCreating = Join-Path $tmpParent ('.' + $SessionId + '.creating')
$databaseDirectory = Join-Path $sessionRoot 'database'
$databasePath = Join-Path $databaseDirectory 'runtime.sqlite3'
$temporaryAuditPath = Join-Path $sessionRoot 'audit'
$expectedFinalAudit = Join-Path $auditParent $SessionId
$resolvedFinalAudit = [System.IO.Path]::GetFullPath($FinalAudit)
if ($resolvedFinalAudit -cne [System.IO.Path]::GetFullPath($expectedFinalAudit)) {
    throw 'planning_live_final_audit_mismatch'
}
$pendingAudit = Join-Path $auditParent ('.' + $SessionId + '.pending')
$pendingWriteStaging = Join-Path $auditParent ('..' + $SessionId + '.pending.tmp')
$finalizingAudit = Join-Path $auditParent ('.' + $SessionId + '.finalizing')
$finalizingWriteStaging = Join-Path $auditParent ('..' + $SessionId + '.finalizing.tmp')
$legacyFinalStaging = Join-Path $auditParent ('.' + $SessionId + '.tmp')
$attemptLock = Join-Path $auditParent ('.' + $SessionId + '.attempted')
$ownershipSentinel = Join-Path $sessionRoot '.planning-live-owner'
$creatingSentinel = Join-Path $sessionCreating '.planning-live-owner'
$ownershipPrefix = 'session=' + $SessionId + ';head=' + $ExpectedHead.ToLowerInvariant()
$ownershipValue = $ownershipPrefix

if (Test-Path -LiteralPath $resolvedFinalAudit) {
    if ($Mode -eq 'Run') {
        throw 'planning_live_already_finalized'
    }
}
if ($Mode -eq 'Run' -and (
    (Test-Path -LiteralPath $sessionRoot) -or
    (Test-Path -LiteralPath $sessionCreating) -or
    (Test-Path -LiteralPath $pendingAudit) -or
    (Test-Path -LiteralPath $pendingWriteStaging) -or
    (Test-Path -LiteralPath $finalizingAudit) -or
    (Test-Path -LiteralPath $finalizingWriteStaging) -or
    (Test-Path -LiteralPath $legacyFinalStaging) -or
    (Test-Path -LiteralPath $attemptLock)
)) {
    throw 'planning_live_one_shot_already_started'
}

foreach ($environmentKey in @(
    'PYTHONPATH', 'PYTHONHOME', 'DATABASE_URL',
    'LLM_BASE_URL', 'LLM_API_KEY', 'LLM_MODEL',
    'OLLAMA_BASE_URL', 'OLLAMA_MODEL', 'OLLAMA_API_KEY',
    'LLM_TIMEOUT_SECONDS', 'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY',
    'http_proxy', 'https_proxy', 'all_proxy'
)) {
    Remove-Item -LiteralPath ('Env:' + $environmentKey) -ErrorAction SilentlyContinue
}
$env:LLM_PROVIDER = 'none'
$env:OPENAI_COMPATIBLE_BASE_URL = ''
$env:OPENAI_COMPATIBLE_MODEL = ''
$env:OPENAI_COMPATIBLE_API_KEY = ''
$env:PLANNING_DIAGNOSTIC_OBSERVABILITY_ALLOWED = 'false'
$env:ENABLE_RAG_DEMO_SEED = 'false'
$env:KNOWLEDGE_BASE_PATH = Join-Path $backendPath 'app\data\knowledge_base'

$executionState = 'launch_failed'
$executeExitCode = -1
$cleanupAttemptCode = 'not_created'
$supervisorExitCode = 5
$terminationConfirmed = $true
$creatingCreatedThisRun = $false
$lockStream = $null
$lockCreatedThisRun = $false
$lockOwnedThisRun = $false
$attemptLockIdentity = ''
$finalOnlyRecovery = $false
$sessionPins = $null
$sessionIdentityVerified = $true
$pinnedSessionRootIdentity = ''
$pinnedDatabaseDirectoryIdentity = ''
$pinnedTemporaryAuditIdentity = ''

if ($Mode -eq 'FinalizeOnly') {
    if (Test-Path -LiteralPath $attemptLock) {
        try {
            $lockStream = [System.IO.File]::Open(
                $attemptLock,
                [System.IO.FileMode]::Open,
                [System.IO.FileAccess]::ReadWrite,
                [System.IO.FileShare]::None
            )
        }
        catch {
            throw 'planning_live_attempt_active'
        }
        $ownershipValue = Read-LockedUtf8File -Stream $lockStream
        $expectedLockPattern = '^' + [regex]::Escape($ownershipPrefix) + ';nonce=[0-9a-f]{32}$'
        if ($ownershipValue -notmatch $expectedLockPattern) {
            $lockStream.Dispose()
            $lockStream = $null
            throw 'planning_live_attempt_lock_invalid'
        }
        $attemptLockIdentity = Get-PlanningLiveStreamIdentity -Stream $lockStream -Directory $false
        Assert-NoLiveSessionPythonProcess -LiteralRunnerPath $runnerPath -ExpectedSessionId $SessionId
        $lockOwnedThisRun = $true
    }
    elseif ((Test-Path -LiteralPath $resolvedFinalAudit) -and
        -not (Test-Path -LiteralPath $sessionRoot) -and
        -not (Test-Path -LiteralPath $sessionCreating)) {
        $finalOnlyRecovery = $true
    }
    else {
        throw 'planning_live_recovery_lock_missing'
    }
    $hasRecoverableAudit = (
        (Test-Path -LiteralPath $pendingAudit) -or
        (Test-Path -LiteralPath $pendingWriteStaging) -or
        (Test-Path -LiteralPath $finalizingAudit) -or
        (Test-Path -LiteralPath $finalizingWriteStaging) -or
        (Test-Path -LiteralPath $legacyFinalStaging) -or
        (Test-Path -LiteralPath $resolvedFinalAudit)
    )
    if ((Test-Path -LiteralPath $sessionRoot) -and -not $hasRecoverableAudit -and
        [string]::IsNullOrWhiteSpace($resolvedProviderEnv)) {
        $lockStream.Dispose()
        $lockStream = $null
        throw 'planning_live_provider_env_required_for_seal'
    }
}

try {
    if ($Mode -eq 'Run') {
        $bootstrapArguments = @(
            '-I', $runnerPath, 'bootstrap',
            '--worktree', $resolvedWorktree,
            '--expected-head', $ExpectedHead.ToLowerInvariant(),
            '--expected-runner-sha256', $ExpectedRunnerSha256.ToLowerInvariant(),
            '--expected-supervisor-sha256', $ExpectedSupervisorSha256.ToLowerInvariant(),
            '--expected-python-sha256', $ExpectedPythonSha256.ToLowerInvariant(),
            '--provider-env', $resolvedProviderEnv,
            '--final-audit', $resolvedFinalAudit,
            '--session-id', $SessionId,
            '--input-price-cny-per-million', '1',
            '--output-price-cny-per-million', '2',
            '--context-token-limit', '1048576',
            '--approved-cost-limit-cny', '4.10'
        )
        $bootstrap = Invoke-BoundedProcess -FilePath $resolvedPython -Arguments $bootstrapArguments -WorkingDirectory $backendPath -TimeoutSeconds 60
        $terminationConfirmed = $bootstrap.TerminationConfirmed
        if (-not $bootstrap.Launched -or $bootstrap.TimedOut -or -not $terminationConfirmed -or $bootstrap.ExitCode -ne 0) {
            $executionState = 'launch_failed'
        }
        else {
            $ownershipValue = $ownershipPrefix + ';nonce=' + [Guid]::NewGuid().ToString('N')
            $lockStream = [System.IO.File]::Open($attemptLock, [System.IO.FileMode]::CreateNew, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
            $lockCreatedThisRun = $true
            $attemptLockIdentity = Get-PlanningLiveStreamIdentity -Stream $lockStream -Directory $false
            $lockBytes = [System.Text.Encoding]::UTF8.GetBytes($ownershipValue)
            $lockStream.Write($lockBytes, 0, $lockBytes.Length)
            $lockStream.Flush($true)
            $lockOwnedThisRun = $true
            [void](New-Item -ItemType Directory -Path $sessionCreating)
            $creatingCreatedThisRun = $true
            $stream = [System.IO.File]::Open($creatingSentinel, [System.IO.FileMode]::CreateNew, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
            try {
                $bytes = [System.Text.Encoding]::UTF8.GetBytes($ownershipValue)
                $stream.Write($bytes, 0, $bytes.Length)
                $stream.Flush($true)
            }
            finally {
                $stream.Dispose()
            }
            $creatingDatabaseDirectory = Join-Path $sessionCreating 'database'
            $creatingAuditPath = Join-Path $sessionCreating 'audit'
            [void](New-Item -ItemType Directory -Path $creatingDatabaseDirectory)
            [void](New-Item -ItemType Directory -Path $creatingAuditPath)
            # Capture the identities before the only authorized rename, then
            # require the persistent post-rename handles to refer to those exact
            # objects.  This closes the creation-to-pin substitution window.
            $createdSessionIdentity = Get-PlanningLivePathIdentity -LiteralPath $sessionCreating -Directory $true
            $createdDatabaseIdentity = Get-PlanningLivePathIdentity -LiteralPath $creatingDatabaseDirectory -Directory $true
            $createdAuditIdentity = Get-PlanningLivePathIdentity -LiteralPath $creatingAuditPath -Directory $true
            [System.IO.Directory]::Move($sessionCreating, $sessionRoot)
            [void](Assert-OwnedSessionDirectory -LiteralPath $sessionRoot -ExpectedParent $tmpParent -ExpectedLeaf $SessionId -ExpectedOwnership $ownershipValue)
            [void](Assert-ExistingLocalPath -LiteralPath $databaseDirectory -Directory $true)
            [void](Assert-ExistingLocalPath -LiteralPath $temporaryAuditPath -Directory $true)
            $sessionEntries = @([System.IO.Directory]::EnumerateFileSystemEntries($sessionRoot) | ForEach-Object {
                [System.IO.Path]::GetFileName($_)
            } | Sort-Object)
            if (($sessionEntries -join '|') -cne '.planning-live-owner|audit|database') {
                throw 'planning_live_session_layout_invalid'
            }
            $sessionPins = Open-PlanningLiveSessionPins -RootPath $sessionRoot -RootParent $tmpParent -RootLeaf $SessionId -DatabasePath $databaseDirectory -AuditPath $temporaryAuditPath -ExpectedRootIdentity $createdSessionIdentity -ExpectedDatabaseIdentity $createdDatabaseIdentity -ExpectedAuditIdentity $createdAuditIdentity
            $pinnedSessionRootIdentity = $sessionPins.RootIdentity
            $pinnedDatabaseDirectoryIdentity = $sessionPins.DatabaseIdentity
            $pinnedTemporaryAuditIdentity = $sessionPins.AuditIdentity
            $env:DATABASE_URL = 'sqlite:///' + $databasePath.Replace('\', '/')

            $migration = Invoke-BoundedPinnedSessionProcess -FilePath $resolvedPython -Arguments @(
                '-I', '-m', 'alembic', '-c', (Join-Path $backendPath 'alembic.ini'),
                '-x', ('planning_live_session=' + $SessionId), 'upgrade', 'head'
            ) -WorkingDirectory $backendPath -TimeoutSeconds 120 -SessionPins $sessionPins
            $terminationConfirmed = $migration.TerminationConfirmed
            $sessionIdentityVerified = [bool]$migration.SessionIdentityVerified
            if (-not $migration.Launched -or $migration.TimedOut -or -not $terminationConfirmed -or $migration.ExitCode -ne 0) {
                $executionState = 'launch_failed'
            }
            else {
                $preflight = Invoke-BoundedPinnedSessionProcess -FilePath $resolvedPython -Arguments (Get-LiveArguments -Command 'preflight') -WorkingDirectory $backendPath -TimeoutSeconds 60 -SessionPins $sessionPins
                $terminationConfirmed = $preflight.TerminationConfirmed
                $sessionIdentityVerified = [bool]$preflight.SessionIdentityVerified
                if (-not $preflight.Launched -or $preflight.TimedOut -or -not $terminationConfirmed -or $preflight.ExitCode -ne 0) {
                    $executionState = 'launch_failed'
                }
                else {
                    # This is the only Provider-capable process and is never retried.
                    $execute = Invoke-BoundedPinnedSessionProcess -FilePath $resolvedPython -Arguments (Get-LiveArguments -Command 'execute') -WorkingDirectory $backendPath -TimeoutSeconds 300 -SessionPins $sessionPins
                    $executeExitCode = $execute.ExitCode
                    $terminationConfirmed = $execute.TerminationConfirmed
                    $sessionIdentityVerified = [bool]$execute.SessionIdentityVerified
                    if ($execute.TimedOut) {
                        $executionState = 'timeout_killed'
                    }
                    elseif (-not $execute.Launched -or -not $terminationConfirmed) {
                        $executionState = 'launch_failed'
                    }
                    else {
                        $executionState = 'completed'
                    }
                }
            }
        }
    }
    else {
        $executionState = 'interrupted'
        $executeExitCode = -1
        if (Test-Path -LiteralPath $sessionRoot) {
            $completeSessionHierarchy = (
                (Test-Path -LiteralPath $databaseDirectory) -and
                (Test-Path -LiteralPath $temporaryAuditPath)
            )
            if ($completeSessionHierarchy) {
                try {
                    if (Test-Path -LiteralPath $ownershipSentinel) {
                        [void](Assert-OwnedSessionDirectory -LiteralPath $sessionRoot -ExpectedParent $tmpParent -ExpectedLeaf $SessionId -ExpectedOwnership $ownershipValue)
                    }
                    else {
                        $fixtureLeaf = $SessionId + '.json'
                        $temporaryFixtureLeaf = '.' + $SessionId + '.tmp'
                        [void](Assert-ResidualSessionDirectoryLayout -LiteralPath $sessionRoot -ExpectedParent $tmpParent -ExpectedLeaf $SessionId -ExpectedFixtureLeaf $fixtureLeaf -ExpectedTemporaryFixtureLeaf $temporaryFixtureLeaf)
                    }
                    $sessionPins = Open-PlanningLiveSessionPins -RootPath $sessionRoot -RootParent $tmpParent -RootLeaf $SessionId -DatabasePath $databaseDirectory -AuditPath $temporaryAuditPath
                    $pinnedSessionRootIdentity = $sessionPins.RootIdentity
                    $pinnedDatabaseDirectoryIdentity = $sessionPins.DatabaseIdentity
                    $pinnedTemporaryAuditIdentity = $sessionPins.AuditIdentity
                }
                catch {
                    $sessionIdentityVerified = $false
                    $terminationConfirmed = $false
                }
            }
            elseif (-not $hasRecoverableAudit) {
                # A seal would inspect or mutate an incomplete hierarchy.  Do not
                # launch it without all three paths pinned to explicit identities.
                $sessionIdentityVerified = $false
                $terminationConfirmed = $false
            }
        }
    }
}
finally {
    $env:LLM_PROVIDER = 'none'
    $env:OPENAI_COMPATIBLE_BASE_URL = ''
    $env:OPENAI_COMPATIBLE_MODEL = ''
    $env:OPENAI_COMPATIBLE_API_KEY = ''
    $env:PLANNING_DIAGNOSTIC_OBSERVABILITY_ALLOWED = 'false'

    # A bounded parent exit is not sufficient proof that a detached Python child
    # also exited.  Audit the approved session marker before any recovery or seal.
    if ($Mode -eq 'Run' -and $lockOwnedThisRun -and $terminationConfirmed) {
        try {
            Assert-NoLiveSessionPythonProcess -LiteralRunnerPath $runnerPath -ExpectedSessionId $SessionId
        }
        catch {
            $terminationConfirmed = $false
        }
    }

    $mayManageSession = $lockOwnedThisRun -or $finalOnlyRecovery
    if ($mayManageSession) {
        $auditRecoveryVerified = $false
        $recoverableAuditPresent = (
            (Test-Path -LiteralPath $pendingAudit) -or
            (Test-Path -LiteralPath $pendingWriteStaging) -or
            (Test-Path -LiteralPath $finalizingAudit) -or
            (Test-Path -LiteralPath $finalizingWriteStaging) -or
            (Test-Path -LiteralPath $legacyFinalStaging) -or
            (Test-Path -LiteralPath $resolvedFinalAudit)
        )
        $recoverArguments = @(
            '-I', $runnerPath, 'recover-audit',
            '--worktree', $resolvedWorktree,
            '--expected-head', $ExpectedHead.ToLowerInvariant(),
            '--expected-runner-sha256', $ExpectedRunnerSha256.ToLowerInvariant(),
            '--expected-supervisor-sha256', $ExpectedSupervisorSha256.ToLowerInvariant(),
            '--expected-python-sha256', $ExpectedPythonSha256.ToLowerInvariant(),
            '--final-audit', $resolvedFinalAudit,
            '--session-id', $SessionId
        )
        if ($terminationConfirmed -and $recoverableAuditPresent) {
            $recovery = Invoke-BoundedProcess -FilePath $resolvedPython -Arguments $recoverArguments -WorkingDirectory $backendPath -TimeoutSeconds 120
            if (-not $recovery.Launched -or $recovery.TimedOut -or -not $recovery.TerminationConfirmed -or $recovery.ExitCode -ne 0) {
                $terminationConfirmed = $false
            }
            else {
                $auditRecoveryVerified = $true
            }
        }
        if ($terminationConfirmed -and -not $auditRecoveryVerified -and (Test-Path -LiteralPath $sessionRoot) -and -not [string]::IsNullOrWhiteSpace($resolvedProviderEnv)) {
            if ($null -eq $sessionPins) {
                $terminationConfirmed = $false
            }
            else {
                $sealArguments = Get-LiveArguments -Command 'seal'
                $sealArguments += @('--execution-state', $executionState, '--execute-exit-code', [string]$executeExitCode)
                $seal = Invoke-BoundedPinnedSessionProcess -FilePath $resolvedPython -Arguments $sealArguments -WorkingDirectory $backendPath -TimeoutSeconds 120 -SessionPins $sessionPins
                $sessionIdentityVerified = [bool]$seal.SessionIdentityVerified
                $sealExitCodeExpected = @(0, 2, 3, 4, 5) -contains $seal.ExitCode
                if (-not $seal.Launched -or $seal.TimedOut -or -not $seal.TerminationConfirmed -or -not $sessionIdentityVerified -or -not $sealExitCodeExpected) {
                    $terminationConfirmed = $false
                }
                else {
                    # The runner's stdout is intentionally discarded.  Its persisted
                    # audit is the authoritative output contract and must be validated
                    # independently before any session data can be removed.
                    $sealedAuditPresent = (
                        (Test-Path -LiteralPath $pendingAudit) -or
                        (Test-Path -LiteralPath $pendingWriteStaging) -or
                        (Test-Path -LiteralPath $finalizingAudit) -or
                        (Test-Path -LiteralPath $finalizingWriteStaging) -or
                        (Test-Path -LiteralPath $legacyFinalStaging) -or
                        (Test-Path -LiteralPath $resolvedFinalAudit)
                    )
                    if ($sealedAuditPresent) {
                        $sealRecovery = Invoke-BoundedProcess -FilePath $resolvedPython -Arguments $recoverArguments -WorkingDirectory $backendPath -TimeoutSeconds 120
                        if ($sealRecovery.Launched -and -not $sealRecovery.TimedOut -and $sealRecovery.TerminationConfirmed -and $sealRecovery.ExitCode -eq 0) {
                            $auditRecoveryVerified = $true
                        }
                        else {
                            $terminationConfirmed = $false
                        }
                    }
                    else {
                        $terminationConfirmed = $false
                    }
                }
            }
        }

        $destructiveCleanupRequired = (
            (Test-Path -LiteralPath $sessionRoot) -or
            (Test-Path -LiteralPath $sessionCreating)
        )
        if ($terminationConfirmed -and $destructiveCleanupRequired -and -not $auditRecoveryVerified) {
            $terminationConfirmed = $false
        }

        # Recovery/seal are also Python children.  Re-audit immediately before
        # destructive cleanup; a CIM failure or any residual child is fail-closed.
        if ($terminationConfirmed) {
            try {
                Assert-NoLiveSessionPythonProcess -LiteralRunnerPath $runnerPath -ExpectedSessionId $SessionId
            }
            catch {
                $terminationConfirmed = $false
            }
        }

        # Keep all three handles pinned through the last child that can observe or
        # mutate the isolated database/audit hierarchy.  Release them only after
        # one final path-to-handle identity check and immediately before the
        # existing handle-bound destructive cleanup takes ownership.
        if ($terminationConfirmed -and $null -ne $sessionPins) {
            try {
                Assert-PlanningLiveSessionPins -Pins $sessionPins
            }
            catch {
                $sessionIdentityVerified = $false
                $terminationConfirmed = $false
            }
        }
        if (
            $terminationConfirmed -and
            (Test-Path -LiteralPath $sessionRoot) -and
            (Test-Path -LiteralPath $databaseDirectory) -and
            (Test-Path -LiteralPath $temporaryAuditPath) -and
            $null -eq $sessionPins
        ) {
            $sessionIdentityVerified = $false
            $terminationConfirmed = $false
        }
        if ($terminationConfirmed -and $null -ne $sessionPins) {
            try {
                Close-PlanningLiveSessionPins -Pins $sessionPins
                $sessionPins = $null
            }
            catch {
                $sessionIdentityVerified = $false
                $terminationConfirmed = $false
            }
        }

        if ($terminationConfirmed) {
            $fixtureLeaf = $SessionId + '.json'
            $temporaryFixtureLeaf = '.' + $SessionId + '.tmp'
            $attemptLockLeaf = '.' + $SessionId + '.attempted'
            $sessionRemoved = $true
            if (Test-Path -LiteralPath $sessionRoot) {
                if (-not $lockOwnedThisRun -or $null -eq $lockStream) {
                    $sessionRemoved = $false
                }
                elseif ($Mode -eq 'FinalizeOnly' -and -not (Test-Path -LiteralPath $ownershipSentinel)) {
                    $sessionRemoved = Remove-LockedResidualSessionDirectory -LiteralPath $sessionRoot -ExpectedParent $tmpParent -ExpectedLeaf $SessionId -ExpectedFixtureLeaf $fixtureLeaf -ExpectedTemporaryFixtureLeaf $temporaryFixtureLeaf -AttemptLockStream $lockStream -AttemptLockPath $attemptLock -AttemptLockParent $auditParent -AttemptLockLeaf $attemptLockLeaf -ExpectedOwnershipPrefix $ownershipPrefix -ExpectedOwnership $ownershipValue -ExpectedRootIdentity $pinnedSessionRootIdentity -ExpectedDatabaseIdentity $pinnedDatabaseDirectoryIdentity -ExpectedAuditIdentity $pinnedTemporaryAuditIdentity
                }
                else {
                    $sessionRemoved = Remove-OwnedSessionDirectory -LiteralPath $sessionRoot -ExpectedParent $tmpParent -ExpectedLeaf $SessionId -ExpectedFixtureLeaf $fixtureLeaf -ExpectedTemporaryFixtureLeaf $temporaryFixtureLeaf -AttemptLockStream $lockStream -AttemptLockPath $attemptLock -AttemptLockParent $auditParent -AttemptLockLeaf $attemptLockLeaf -ExpectedOwnershipPrefix $ownershipPrefix -ExpectedOwnership $ownershipValue -ExpectedRootIdentity $pinnedSessionRootIdentity -ExpectedDatabaseIdentity $pinnedDatabaseDirectoryIdentity -ExpectedAuditIdentity $pinnedTemporaryAuditIdentity
                }
            }

            $creatingRemoved = $true
            if (Test-Path -LiteralPath $sessionCreating) {
                if (-not $lockOwnedThisRun -or $null -eq $lockStream) {
                    $creatingRemoved = $false
                }
                elseif (-not (Test-Path -LiteralPath $creatingSentinel)) {
                    if ($Mode -eq 'FinalizeOnly' -or $creatingCreatedThisRun) {
                        $creatingRemoved = Remove-LockedResidualSessionDirectory -LiteralPath $sessionCreating -ExpectedParent $tmpParent -ExpectedLeaf ('.' + $SessionId + '.creating') -ExpectedFixtureLeaf $fixtureLeaf -ExpectedTemporaryFixtureLeaf $temporaryFixtureLeaf -AttemptLockStream $lockStream -AttemptLockPath $attemptLock -AttemptLockParent $auditParent -AttemptLockLeaf $attemptLockLeaf -ExpectedOwnershipPrefix $ownershipPrefix -ExpectedOwnership $ownershipValue
                    }
                    else {
                        $creatingRemoved = $false
                    }
                }
                elseif ($Mode -eq 'FinalizeOnly' -or $creatingCreatedThisRun) {
                    # A crash can leave the owner sentinel at any strict UTF-8
                    # prefix of the exact nonce ownership value.  The external,
                    # exclusively held attempt lock is the recovery authority.
                    $creatingRemoved = Remove-PartialOwnedCreatingDirectory -LiteralPath $sessionCreating -ExpectedParent $tmpParent -ExpectedLeaf ('.' + $SessionId + '.creating') -ExpectedFixtureLeaf $fixtureLeaf -ExpectedTemporaryFixtureLeaf $temporaryFixtureLeaf -AttemptLockStream $lockStream -AttemptLockPath $attemptLock -AttemptLockParent $auditParent -AttemptLockLeaf $attemptLockLeaf -ExpectedOwnershipPrefix $ownershipPrefix -ExpectedOwnership $ownershipValue
                }
                else {
                    $creatingRemoved = Remove-OwnedSessionDirectory -LiteralPath $sessionCreating -ExpectedParent $tmpParent -ExpectedLeaf ('.' + $SessionId + '.creating') -ExpectedFixtureLeaf $fixtureLeaf -ExpectedTemporaryFixtureLeaf $temporaryFixtureLeaf -AttemptLockStream $lockStream -AttemptLockPath $attemptLock -AttemptLockParent $auditParent -AttemptLockLeaf $attemptLockLeaf -ExpectedOwnershipPrefix $ownershipPrefix -ExpectedOwnership $ownershipValue
                }
            }
            if (-not $sessionRemoved -or -not $creatingRemoved) {
                # Keep the external nonce lock and all residuals for a later,
                # explicitly authorized FinalizeOnly inspection.
                $terminationConfirmed = $false
            }
            if ($terminationConfirmed -and $sessionRemoved -and $creatingRemoved -and
                -not (Test-Path -LiteralPath $databasePath) -and
                -not (Test-Path -LiteralPath $temporaryAuditPath)) {
                $cleanupAttemptCode = 'completed'
            }
            else {
                $cleanupAttemptCode = 'failed'
            }
        }
        else {
            $cleanupAttemptCode = 'failed'
        }

        if ($terminationConfirmed) {
            $finalizeArguments = @(
                '-I', $runnerPath, 'finalize',
                '--worktree', $resolvedWorktree,
                '--expected-head', $ExpectedHead.ToLowerInvariant(),
                '--expected-runner-sha256', $ExpectedRunnerSha256.ToLowerInvariant(),
                '--expected-supervisor-sha256', $ExpectedSupervisorSha256.ToLowerInvariant(),
                '--expected-python-sha256', $ExpectedPythonSha256.ToLowerInvariant(),
                '--final-audit', $resolvedFinalAudit,
                '--session-id', $SessionId,
                '--cleanup-attempt-code', $cleanupAttemptCode
            )
            $finalize = Invoke-BoundedProcess -FilePath $resolvedPython -Arguments $finalizeArguments -WorkingDirectory $backendPath -TimeoutSeconds 120
            $finalizeExitCodeExpected = @(0, 3) -contains $finalize.ExitCode
            if ($finalize.Launched -and -not $finalize.TimedOut -and $finalize.TerminationConfirmed -and $finalizeExitCodeExpected) {
                $supervisorExitCode = $finalize.ExitCode
                $finalPublicationVerified = $false
                if (Test-Path -LiteralPath $resolvedFinalAudit) {
                    $finalVerification = Invoke-BoundedProcess -FilePath $resolvedPython -Arguments $recoverArguments -WorkingDirectory $backendPath -TimeoutSeconds 120
                    if ($finalVerification.Launched -and -not $finalVerification.TimedOut -and $finalVerification.TerminationConfirmed -and $finalVerification.ExitCode -eq 0) {
                        $finalPublicationVerified = $true
                    }
                    else {
                        $supervisorExitCode = 5
                    }
                }
                else {
                    $supervisorExitCode = 5
                }
                if ($lockOwnedThisRun -and $finalPublicationVerified) {
                    $releaseAttemptLock = $true
                    try {
                        Assert-NoLiveSessionPythonProcess -LiteralRunnerPath $runnerPath -ExpectedSessionId $SessionId
                    }
                    catch {
                        $releaseAttemptLock = $false
                        $supervisorExitCode = 5
                    }
                    if ($releaseAttemptLock) {
                        $lockStream.Dispose()
                        $lockStream = $null
                        if (-not (Remove-OwnedAttemptLock -LiteralPath $attemptLock -ExpectedOwnership $ownershipValue -ExpectedIdentity $attemptLockIdentity)) {
                            $supervisorExitCode = 5
                        }
                        else {
                            $lockOwnedThisRun = $false
                        }
                    }
                }
            }
        }
    }
    if ($null -ne $sessionPins) {
        try {
            Close-PlanningLiveSessionPins -Pins $sessionPins
        }
        catch {
            $supervisorExitCode = 5
        }
        finally {
            $sessionPins = $null
        }
    }
    if ($null -ne $lockStream) {
        $lockStream.Dispose()
        $lockStream = $null
    }
    if ($lockCreatedThisRun -and -not $lockOwnedThisRun -and -not [string]::IsNullOrWhiteSpace($attemptLockIdentity) -and -not (Test-Path -LiteralPath $sessionRoot) -and -not (Test-Path -LiteralPath $sessionCreating) -and -not (Test-Path -LiteralPath $resolvedFinalAudit)) {
        [void](Remove-OwnedAttemptLock -LiteralPath $attemptLock -ExpectedOwnership $ownershipValue -ExpectedIdentity $attemptLockIdentity)
    }
}

exit $supervisorExitCode
