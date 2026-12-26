#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <unknwn.h>
#include <ocidl.h>
#include <oleauto.h>
#include <stdint.h>
#include <string.h>
#include <wchar.h>

// Official Windows SDK xamlom.h definitions (64-bit exact ABI)
typedef unsigned long long InstanceHandle;

typedef enum VisualMutationType {
    Add = 0,
    Remove = 1
} VisualMutationType;

typedef enum BaseValueSource {
    BaseValueSourceUnknown = 0,
    BaseValueSourceDefault = 1,
    BaseValueSourceBuiltInStyle = 2,
    BaseValueSourceStyle = 3,
    BaseValueSourceLocal = 4
} BaseValueSource;

typedef enum VisualElementState {
    ErrorResolved = 0,
    ErrorResourceNotFound = 1,
    ErrorInvalidResource = 2
} VisualElementState;

typedef struct VisualElement {
    InstanceHandle Handle;
    InstanceHandle SrcInfoFileName; // Note: SourceInfo struct in xamlom.h! Wait - let's match SourceInfo exact layout!
} VisualElement_Dummy;

// Exact SourceInfo & VisualElement & PropertyChainValue structs from Windows 10/11 SDK <xamlom.h>
typedef struct SourceInfo {
    BSTR FileName;
    unsigned int LineNumber;
    unsigned int ColumnNumber;
    unsigned int CharacterPosition;
    BSTR Hash;
} SourceInfo;

typedef struct VisualElementReal {
    InstanceHandle Handle;
    SourceInfo SrcInfo;
    BSTR Type;
    BSTR Name;
    unsigned int NumChildren;
} VisualElementReal;

typedef struct PropertyChainSource {
    InstanceHandle Handle;
    BSTR TargetType;
    BSTR Name;
    BaseValueSource Source;
    SourceInfo SrcInfo;
} PropertyChainSource;

typedef enum MetadataBit {
    None = 0x0,
    IsValueHandle = 0x1,
    IsPropertyReadOnly = 0x2,
    IsValueCollection = 0x4,
    IsValueCollectionReadOnly = 0x8,
    IsValueBindingExpression = 0x10,
    IsValueNull = 0x20,
    IsValueHandleAndEvaluatedValue = 0x40
} MetadataBit;

typedef struct PropertyChainValue {
    unsigned int Index;
    BSTR Type;
    BSTR DeclaringType;
    BSTR ValueType;
    BSTR ItemType;
    BSTR Value;
    BOOL Overridden;
    long long MetadataBits;
    BSTR PropertyName;
    unsigned int PropertyChainIndex;
} PropertyChainValue;

typedef struct EnumType {
    BSTR Name;
    SAFEARRAY *ValueInts;
    SAFEARRAY *ValueStrings;
} EnumType;

// {AA7A8931-80E4-4FEC-8F3B-553F87B4966E}
static const GUID IID_IVisualTreeServiceCallback_Local =
    {0xAA7A8931, 0x80E4, 0x4FEC, {0x8F, 0x3B, 0x55, 0x3F, 0x87, 0xB4, 0x96, 0x6E}};

// {BAD9EB88-AE77-4397-B948-5FA2DB0A19EA}
static const GUID IID_IVisualTreeServiceCallback2_Local =
    {0xBAD9EB88, 0xAE77, 0x4397, {0xB9, 0x48, 0x5F, 0xA2, 0xDB, 0x0A, 0x19, 0xEA}};

// {A593B11A-D17F-48BB-8F66-83910731C8A5}
static const GUID IID_IVisualTreeService_Local =
    {0xA593B11A, 0xD17F, 0x48BB, {0x8F, 0x66, 0x83, 0x91, 0x07, 0x31, 0xC8, 0xA5}};

// {18C9E2B6-3F43-4116-9F2B-FF935D7770D2} (xamlom.h: IXamlDiagnostics)
static const GUID IID_IXamlDiagnostics_Local =
    {0x18C9E2B6, 0x3F43, 0x4116, {0x9F, 0x2B, 0xFF, 0x93, 0x5D, 0x77, 0x70, 0xD2}};

// {3CBCF1BF-2F76-4E9C-96AB-E84B37972554} (windows.ui.xaml.hosting.desktopwindowxamlsource.h)
static const GUID IID_IDesktopWindowXamlSourceNative_Local =
    {0x3CBCF1BF, 0x2F76, 0x4E9C, {0x96, 0xAB, 0xE8, 0x4B, 0x37, 0x97, 0x25, 0x54}};

// {D585BFE1-00FF-51BE-BA1D-A1329956EA0A} (Windows.UI.Xaml.Hosting.IDesktopWindowXamlSource)
static const GUID IID_IDesktopWindowXamlSource_Local =
    {0xD585BFE1, 0x00FF, 0x51BE, {0xBA, 0x1D, 0xA1, 0x32, 0x99, 0x56, 0xEA, 0x0A}};

// {D531C629-AD2C-5F6B-ADCF-FB87287D18D7} (Windows.UI.Xaml.IUIElement10)
static const GUID IID_IUIElement10_Local =
    {0xD531C629, 0xAD2C, 0x5F6B, {0xAD, 0xCF, 0xFB, 0x87, 0x28, 0x7D, 0x18, 0xD7}};

// {34B50756-1696-5B6D-8E9B-C71464CCAD5A} (Windows.UI.Xaml.IXamlRoot)
static const GUID IID_IXamlRoot_Local =
    {0x34B50756, 0x1696, 0x5B6D, {0x8E, 0x9B, 0xC7, 0x14, 0x64, 0xCC, 0xAD, 0x5A}};

// Custom CLSID for AuroraTaskbarTAP v4 (per-monitor): {D4E8A9B2-71F3-4C6D-9A2E-8B5F1C3D4E61}
static const GUID CLSID_AuroraTaskbarTAP =
    {0xD4E8A9B2, 0x71F3, 0x4C6D, {0x9A, 0x2E, 0x8B, 0x5F, 0x1C, 0x3D, 0x4E, 0x61}};

MIDL_INTERFACE("AA7A8931-80E4-4FEC-8F3B-553F87B4966E")
IVisualTreeServiceCallback_Local : public IUnknown {
public:
    virtual HRESULT STDMETHODCALLTYPE OnVisualTreeChange(
        InstanceHandle parent,
        VisualElementReal element,
        VisualMutationType mutationType) = 0;
};

MIDL_INTERFACE("BAD9EB88-AE77-4397-B948-5FA2DB0A19EA")
IVisualTreeServiceCallback2_Local : public IVisualTreeServiceCallback_Local {
public:
    virtual HRESULT STDMETHODCALLTYPE OnElementStateChanged(
        InstanceHandle element,
        VisualElementState elementState,
        LPCWSTR context) = 0;
};

MIDL_INTERFACE("A593B11A-D17F-48BB-8F66-83910731C8A5")
IVisualTreeService_Local : public IUnknown {
public:
    virtual HRESULT STDMETHODCALLTYPE AdviseVisualTreeChange(IVisualTreeServiceCallback_Local *pCallback) = 0;
    virtual HRESULT STDMETHODCALLTYPE UnadviseVisualTreeChange(IVisualTreeServiceCallback_Local *pCallback) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetEnums(unsigned int *pCount, EnumType **ppEnums) = 0;
    virtual HRESULT STDMETHODCALLTYPE CreateInstance(BSTR typeName, BSTR value, InstanceHandle *pInstanceHandle) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetPropertyValuesChain(
        InstanceHandle instanceHandle,
        unsigned int *pSourceCount,
        PropertyChainSource **ppPropertySources,
        unsigned int *pPropertyCount,
        PropertyChainValue **ppPropertyValues) = 0;
    virtual HRESULT STDMETHODCALLTYPE SetProperty(InstanceHandle instanceHandle, InstanceHandle value, unsigned int propertyIndex) = 0;
    virtual HRESULT STDMETHODCALLTYPE ClearProperty(InstanceHandle instanceHandle, unsigned int propertyIndex) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetCollectionCount(InstanceHandle instanceHandle, unsigned int *pCollectionSize) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetCollectionElements(InstanceHandle instanceHandle, unsigned int startIndex, unsigned int *pElementCount, VisualElementReal **ppElementValues) = 0;
    virtual HRESULT STDMETHODCALLTYPE AddChild(InstanceHandle parent, InstanceHandle child, unsigned int index) = 0;
    virtual HRESULT STDMETHODCALLTYPE RemoveChild(InstanceHandle parent, unsigned int index) = 0;
    virtual HRESULT STDMETHODCALLTYPE ClearChildren(InstanceHandle parent) = 0;
};

struct IInspectable_Local : public IUnknown {
    virtual HRESULT STDMETHODCALLTYPE GetIids(ULONG *iidCount, IID **iids) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetRuntimeClassName(void **className) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetTrustLevel(int *trustLevel) = 0;
};

struct IXamlDiagnostics_Local : public IUnknown {
    virtual HRESULT STDMETHODCALLTYPE GetDispatcher(IInspectable_Local **ppDispatcher) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetUiLayer(IInspectable_Local **ppLayer) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetApplication(IInspectable_Local **ppApplication) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetIInspectableFromHandle(InstanceHandle instanceHandle, IInspectable_Local **ppInstance) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetHandleFromIInspectable(IInspectable_Local *pInstance, InstanceHandle *pHandle) = 0;
    virtual HRESULT STDMETHODCALLTYPE HitTest(RECT rect, unsigned int *pCount, InstanceHandle **ppInstanceHandles) = 0;
    virtual HRESULT STDMETHODCALLTYPE RegisterInstance(IInspectable_Local *pInstance, InstanceHandle *pInstanceHandle) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetInitializationData(BSTR *pInitializationData) = 0;
};

struct IDesktopWindowXamlSourceNative_Local : public IUnknown {
    virtual HRESULT STDMETHODCALLTYPE AttachToWindow(HWND parentWnd) = 0;
    virtual HRESULT STDMETHODCALLTYPE get_WindowHandle(HWND *hWnd) = 0;
};

struct IDesktopWindowXamlSource_Local : public IInspectable_Local {
    virtual HRESULT STDMETHODCALLTYPE get_Content(IInspectable_Local **value) = 0;
};

struct WinRtSizeF {
    float Width;
    float Height;
};

struct IUIElement10_Local : public IInspectable_Local {
    virtual HRESULT STDMETHODCALLTYPE get_ActualOffset(void *value) = 0;
    virtual HRESULT STDMETHODCALLTYPE get_ActualSize(void *value) = 0;
    virtual HRESULT STDMETHODCALLTYPE get_XamlRoot(IInspectable_Local **value) = 0;
};

struct IXamlRoot_Local : public IInspectable_Local {
    virtual HRESULT STDMETHODCALLTYPE get_Content(IInspectable_Local **value) = 0;
    virtual HRESULT STDMETHODCALLTYPE get_Size(WinRtSizeF *value) = 0;
    virtual HRESULT STDMETHODCALLTYPE get_RasterizationScale(double *value) = 0;
};

// Shared memory control block v2 mapped between AuroraDesktop.exe and Explorer XAML thread.
// Supports independent per-monitor taskbar modes keyed by top-level taskbar HWND.
#define AURORA_SHARED_MEM_NAME L"Local\\AuroraTaskbarSharedState_v2"
#define AURORA_MAX_TASKBAR_ENTRIES 16

#pragma pack(push, 1)
struct AuroraTaskbarEntry {
    uint64_t hwnd;       // Top-level taskbar HWND (Shell_TrayWnd or Shell_SecondaryTrayWnd)
    uint32_t mode;       // 0 = Clear (0.0), 1 = Light Glass (0.32), 2 = Deep Aurora Glass (0.68), 3 = System Default
    uint32_t reserved;
};

struct AuroraSharedTaskbarConfig {
    uint32_t version;
    uint32_t default_mode; // Fallback mode when a taskbar HWND isn't listed in entries[]
    uint32_t show_line;    // 0 = hide top 1px stroke, 1 = show top 1px stroke
    uint32_t entry_count;  // Number of valid entries in entries[] (0..AURORA_MAX_TASKBAR_ENTRIES)
    AuroraTaskbarEntry entries[AURORA_MAX_TASKBAR_ENTRIES];
};
#pragma pack(pop)

static HANDLE g_hMapFile = NULL;
static AuroraSharedTaskbarConfig *g_pShared = NULL;
static uint32_t g_lastAppliedVersion = 0;

static IVisualTreeService_Local *g_pVts = NULL;
static IXamlDiagnostics_Local *g_pXamlDiag = NULL;
static UINT_PTR g_uiTimerId = 0;

#define MAX_TRACKED_HANDLES 32
struct TrackedElement {
    InstanceHandle handle;
    HWND trayHwnd;
};

static TrackedElement g_bgFills[MAX_TRACKED_HANDLES] = {{0, NULL}};
static int g_bgFillCount = 0;
static TrackedElement g_bgStrokes[MAX_TRACKED_HANDLES] = {{0, NULL}};
static int g_bgStrokeCount = 0;

#define MAX_XAML_SOURCES 32
struct TrackedXamlSource {
    InstanceHandle handle;
    HWND trayHwnd;
    uintptr_t contentId;
};

static TrackedXamlSource g_xamlSources[MAX_XAML_SOURCES] = {{0, NULL, 0}};
static int g_xamlSourceCount = 0;

// Visual tree ancestry tracking so only TaskbarFrame rectangles are styled,
// never SystemTray overflow popups (TopLevelWindowForOverflowXamlIsland) or flyouts.
enum VisualNodeFlags : uint8_t {
    NODE_NONE = 0,
    NODE_TASKBAR_FRAME = 1 << 0,
    NODE_EXCLUDED_CONTAINER = 1 << 1,
    NODE_XAML_SOURCE = 1 << 2,
};

enum SlotState : uint8_t {
    SLOT_EMPTY = 0,
    SLOT_OCCUPIED = 1,
    SLOT_TOMBSTONE = 2,
};

struct VisualNode {
    InstanceHandle key;
    InstanceHandle parent;
    HWND hostHwnd;
    uint8_t flags;
    uint8_t state;
};

static VisualNode *g_nodeTable = NULL;
static size_t g_nodeCap = 0;
static size_t g_nodeOccupied = 0;
static size_t g_nodeTombstones = 0;

static inline wchar_t LowerAscii(wchar_t c) {
    return (c >= L'A' && c <= L'Z') ? (wchar_t)(c + (L'a' - L'A')) : c;
}

static bool ContainsInsensitive(const wchar_t *haystack, const wchar_t *needle) {
    if (!haystack || !needle || !*needle) return false;
    for (const wchar_t *h = haystack; *h; ++h) {
        const wchar_t *a = h;
        const wchar_t *b = needle;
        while (*a && *b && LowerAscii(*a) == LowerAscii(*b)) {
            ++a;
            ++b;
        }
        if (*b == L'\0') return true;
    }
    return false;
}

static const wchar_t *const kExcludedTokens[] = {
    L"Overflow",
    L"Popup",
    L"Flyout",
    L"SystemTray",
    L"NotifyIcon",
    L"ToolTip",
    L"Menu",
};

static bool ContainsExcludedToken(const wchar_t *s) {
    if (!s || !*s) return false;
    for (size_t i = 0; i < sizeof(kExcludedTokens) / sizeof(kExcludedTokens[0]); ++i) {
        if (ContainsInsensitive(s, kExcludedTokens[i])) {
            return true;
        }
    }
    return false;
}

static uint8_t ComputeNodeFlags(const wchar_t *typeStr, const wchar_t *nameStr) {
    uint8_t flags = NODE_NONE;
    if (ContainsInsensitive(typeStr, L"TaskbarFrame") ||
        ContainsInsensitive(nameStr, L"TaskbarFrame") ||
        ContainsInsensitive(typeStr, L"TaskbarBackground") ||
        ContainsInsensitive(nameStr, L"TaskbarBackground")) {
        flags |= NODE_TASKBAR_FRAME;
    }
    if (ContainsInsensitive(typeStr, L"DesktopWindowXamlSource")) {
        flags |= NODE_XAML_SOURCE;
    }
    if (ContainsExcludedToken(typeStr) || ContainsExcludedToken(nameStr)) {
        flags |= NODE_EXCLUDED_CONTAINER;
    }
    return flags;
}

static inline size_t HashInstanceHandle(InstanceHandle key, size_t mask) {
    uint64_t h = (uint64_t)key * 11400714819323198485ULL;
    h ^= (h >> 30);
    return (size_t)(h & mask);
}

static bool NodeTableEnsureCapacity(size_t newCap) {
    VisualNode *newBuf = (VisualNode *)HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, newCap * sizeof(VisualNode));
    if (!newBuf) return false;
    size_t mask = newCap - 1;
    if (g_nodeTable) {
        for (size_t i = 0; i < g_nodeCap; ++i) {
            if (g_nodeTable[i].state == SLOT_OCCUPIED) {
                size_t idx = HashInstanceHandle(g_nodeTable[i].key, mask);
                while (newBuf[idx].state == SLOT_OCCUPIED) {
                    idx = (idx + 1) & mask;
                }
                newBuf[idx] = g_nodeTable[i];
            }
        }
        HeapFree(GetProcessHeap(), 0, g_nodeTable);
    }
    g_nodeTable = newBuf;
    g_nodeCap = newCap;
    g_nodeTombstones = 0;
    return true;
}

static void NodeTableClear() {
    if (g_nodeTable) {
        HeapFree(GetProcessHeap(), 0, g_nodeTable);
        g_nodeTable = NULL;
    }
    g_nodeCap = 0;
    g_nodeOccupied = 0;
    g_nodeTombstones = 0;
}

static void NodeTablePut(InstanceHandle handle, InstanceHandle parent, uint8_t flags, HWND hostHwnd = NULL) {
    if (!handle) return;
    if (g_nodeCap == 0) {
        if (!NodeTableEnsureCapacity(2048)) return;
    } else if ((g_nodeOccupied + g_nodeTombstones + 1) * 100 >= g_nodeCap * 65) {
        size_t nextCap = (g_nodeOccupied * 2 >= g_nodeCap) ? (g_nodeCap * 2) : g_nodeCap;
        if (!NodeTableEnsureCapacity(nextCap)) return;
    }
    size_t mask = g_nodeCap - 1;
    size_t idx = HashInstanceHandle(handle, mask);
    size_t firstTombstone = (size_t)-1;
    for (size_t step = 0; step < g_nodeCap; ++step) {
        VisualNode &slot = g_nodeTable[idx];
        if (slot.state == SLOT_EMPTY) {
            size_t target = (firstTombstone != (size_t)-1) ? firstTombstone : idx;
            if (g_nodeTable[target].state == SLOT_TOMBSTONE && g_nodeTombstones > 0) {
                --g_nodeTombstones;
            }
            g_nodeTable[target].key = handle;
            g_nodeTable[target].parent = parent;
            g_nodeTable[target].hostHwnd = hostHwnd;
            g_nodeTable[target].flags = flags;
            g_nodeTable[target].state = SLOT_OCCUPIED;
            ++g_nodeOccupied;
            return;
        }
        if (slot.state == SLOT_OCCUPIED && slot.key == handle) {
            slot.parent = parent;
            slot.flags = flags;
            if (hostHwnd != NULL) {
                slot.hostHwnd = hostHwnd;
            }
            return;
        }
        if (slot.state == SLOT_TOMBSTONE && firstTombstone == (size_t)-1) {
            firstTombstone = idx;
        }
        idx = (idx + 1) & mask;
    }
}

static void NodeTableSetHostHwnd(InstanceHandle handle, HWND hostHwnd) {
    if (!handle || !hostHwnd || !g_nodeTable || g_nodeCap == 0) return;
    size_t mask = g_nodeCap - 1;
    size_t idx = HashInstanceHandle(handle, mask);
    for (size_t step = 0; step < g_nodeCap; ++step) {
        VisualNode &slot = g_nodeTable[idx];
        if (slot.state == SLOT_EMPTY) return;
        if (slot.state == SLOT_OCCUPIED && slot.key == handle) {
            slot.hostHwnd = hostHwnd;
            return;
        }
        idx = (idx + 1) & mask;
    }
}

static bool NodeTableGet(InstanceHandle handle, InstanceHandle *outParent, uint8_t *outFlags, HWND *outHostHwnd = NULL) {
    if (!handle || !g_nodeTable || g_nodeCap == 0) return false;
    size_t mask = g_nodeCap - 1;
    size_t idx = HashInstanceHandle(handle, mask);
    for (size_t step = 0; step < g_nodeCap; ++step) {
        const VisualNode &slot = g_nodeTable[idx];
        if (slot.state == SLOT_EMPTY) return false;
        if (slot.state == SLOT_OCCUPIED && slot.key == handle) {
            if (outParent) *outParent = slot.parent;
            if (outFlags) *outFlags = slot.flags;
            if (outHostHwnd) *outHostHwnd = slot.hostHwnd;
            return true;
        }
        idx = (idx + 1) & mask;
    }
    return false;
}

static void NodeTableRemove(InstanceHandle handle) {
    if (!handle || !g_nodeTable || g_nodeCap == 0) return;
    size_t mask = g_nodeCap - 1;
    size_t idx = HashInstanceHandle(handle, mask);
    for (size_t step = 0; step < g_nodeCap; ++step) {
        VisualNode &slot = g_nodeTable[idx];
        if (slot.state == SLOT_EMPTY) return;
        if (slot.state == SLOT_OCCUPIED && slot.key == handle) {
            slot.state = SLOT_TOMBSTONE;
            slot.key = 0;
            slot.parent = 0;
            slot.hostHwnd = NULL;
            slot.flags = 0;
            if (g_nodeOccupied > 0) --g_nodeOccupied;
            ++g_nodeTombstones;
            return;
        }
        idx = (idx + 1) & mask;
    }
}

static bool HasExcludedAncestor(InstanceHandle parent) {
    InstanceHandle cur = parent;
    for (int hop = 0; hop < 48 && cur != 0; ++hop) {
        InstanceHandle nextParent = 0;
        uint8_t flags = 0;
        if (!NodeTableGet(cur, &nextParent, &flags)) {
            return false;
        }
        if (flags & NODE_EXCLUDED_CONTAINER) {
            return true;
        }
        if (nextParent == cur) {
            break;
        }
        cur = nextParent;
    }
    return false;
}

#define MAX_PENDING_HANDLES 32
struct PendingHandle {
    InstanceHandle handle;
    bool isStroke;
    int retries;
};

static PendingHandle g_pending[MAX_PENDING_HANDLES] = {{0, false, 0}};
static int g_pendingCount = 0;

static void AddPending(InstanceHandle h, bool isStroke) {
    if (!h) return;
    for (int i = 0; i < g_pendingCount; ++i) {
        if (g_pending[i].handle == h) {
            g_pending[i].isStroke = isStroke;
            return;
        }
    }
    if (g_pendingCount < MAX_PENDING_HANDLES) {
        g_pending[g_pendingCount++] = {h, isStroke, 0};
    }
}

static void RemovePending(InstanceHandle h) {
    for (int i = 0; i < g_pendingCount; ++i) {
        if (g_pending[i].handle == h) {
            g_pending[i] = g_pending[g_pendingCount - 1];
            --g_pendingCount;
            return;
        }
    }
}

static void AddHandle(TrackedElement *arr, int *count, InstanceHandle h, HWND trayHwnd) {
    for (int i = 0; i < *count; ++i) {
        if (arr[i].handle == h) {
            if (trayHwnd != NULL) arr[i].trayHwnd = trayHwnd;
            return;
        }
    }
    if (*count < MAX_TRACKED_HANDLES) {
        arr[(*count)++] = {h, trayHwnd};
    }
}

static void RemoveHandle(TrackedElement *arr, int *count, InstanceHandle h) {
    for (int i = 0; i < *count; ++i) {
        if (arr[i].handle == h) {
            arr[i] = arr[*count - 1];
            (*count)--;
            return;
        }
    }
}

static void AddOrUpdateXamlSource(InstanceHandle h, HWND trayHwnd, uintptr_t contentId) {
    if (!h || !trayHwnd) return;
    for (int i = 0; i < g_xamlSourceCount; ++i) {
        if (g_xamlSources[i].handle == h) {
            g_xamlSources[i].trayHwnd = trayHwnd;
            if (contentId != 0) g_xamlSources[i].contentId = contentId;
            return;
        }
    }
    if (g_xamlSourceCount < MAX_XAML_SOURCES) {
        g_xamlSources[g_xamlSourceCount++] = {h, trayHwnd, contentId};
    }
}

static void RemoveXamlSource(InstanceHandle h) {
    for (int i = 0; i < g_xamlSourceCount; ++i) {
        if (g_xamlSources[i].handle == h) {
            g_xamlSources[i] = g_xamlSources[g_xamlSourceCount - 1];
            --g_xamlSourceCount;
            return;
        }
    }
}

static uintptr_t GetCanonicalIdentity(IUnknown *pUnk) {
    if (!pUnk) return 0;
    IUnknown *pCanon = NULL;
    if (SUCCEEDED(pUnk->QueryInterface(IID_IUnknown, (void **)&pCanon)) && pCanon) {
        uintptr_t id = (uintptr_t)pCanon;
        pCanon->Release();
        return id;
    }
    return (uintptr_t)pUnk;
}

static bool TryInspectXamlSource(InstanceHandle srcHandle, HWND *outHwnd, uintptr_t *outContentId) {
    if (outHwnd) *outHwnd = NULL;
    if (outContentId) *outContentId = 0;
    if (!g_pXamlDiag || !srcHandle) return false;

    IInspectable_Local *pInsp = NULL;
    if (FAILED(g_pXamlDiag->GetIInspectableFromHandle(srcHandle, &pInsp)) || !pInsp) {
        return false;
    }

    bool ok = false;
    IDesktopWindowXamlSourceNative_Local *pNative = NULL;
    if (SUCCEEDED(pInsp->QueryInterface(IID_IDesktopWindowXamlSourceNative_Local, (void **)&pNative)) && pNative) {
        HWND childHwnd = NULL;
        if (SUCCEEDED(pNative->get_WindowHandle(&childHwnd)) && childHwnd) {
            HWND rootHwnd = GetAncestor(childHwnd, GA_ROOT);
            if (!rootHwnd) rootHwnd = GetParent(childHwnd);
            if (!rootHwnd) rootHwnd = childHwnd;
            if (outHwnd) *outHwnd = rootHwnd;
            ok = (rootHwnd != NULL);
        }
        pNative->Release();
    }

    if (ok && outContentId) {
        IDesktopWindowXamlSource_Local *pSrc = NULL;
        if (SUCCEEDED(pInsp->QueryInterface(IID_IDesktopWindowXamlSource_Local, (void **)&pSrc)) && pSrc) {
            IInspectable_Local *pContent = NULL;
            if (SUCCEEDED(pSrc->get_Content(&pContent)) && pContent) {
                *outContentId = GetCanonicalIdentity(pContent);
                pContent->Release();
            }
            pSrc->Release();
        }
    }

    pInsp->Release();
    return ok;
}

static void EnsureSharedMemory() {
    if (g_pShared) return;
    g_hMapFile = OpenFileMappingW(FILE_MAP_READ, FALSE, AURORA_SHARED_MEM_NAME);
    if (!g_hMapFile) {
        g_hMapFile = CreateFileMappingW(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, sizeof(AuroraSharedTaskbarConfig), AURORA_SHARED_MEM_NAME);
    }
    if (g_hMapFile) {
        g_pShared = (AuroraSharedTaskbarConfig *)MapViewOfFile(g_hMapFile, FILE_MAP_READ, 0, 0, sizeof(AuroraSharedTaskbarConfig));
    }
}

static void ReadSharedSnapshot(AuroraSharedTaskbarConfig *out) {
    memset(out, 0, sizeof(*out));
    EnsureSharedMemory();
    if (!g_pShared) {
        out->default_mode = 0;
        out->show_line = 0;
        out->entry_count = 0;
        return;
    }
    for (int attempt = 0; attempt < 3; ++attempt) {
        uint32_t v1 = g_pShared->version;
        memcpy(out, g_pShared, sizeof(*out));
        uint32_t v2 = g_pShared->version;
        if (v1 == v2) break;
    }
    if (out->entry_count > AURORA_MAX_TASKBAR_ENTRIES) {
        out->entry_count = AURORA_MAX_TASKBAR_ENTRIES;
    }
    g_lastAppliedVersion = out->version;
}

static HWND ResolveTaskbarHwnd(InstanceHandle handle, const AuroraSharedTaskbarConfig *cfg) {
    if (!handle) return NULL;

    // Tier 1: Walk cached visual-tree ancestry for an attached DesktopWindowXamlSource HWND
    InstanceHandle cur = handle;
    InstanceHandle rootHandle = handle;
    for (int hop = 0; hop < 48 && cur != 0; ++hop) {
        InstanceHandle nextParent = 0;
        uint8_t flags = 0;
        HWND hostHwnd = NULL;
        if (!NodeTableGet(cur, &nextParent, &flags, &hostHwnd)) {
            break;
        }
        if (hostHwnd != NULL && IsWindow(hostHwnd)) {
            if (cur != handle) NodeTableSetHostHwnd(handle, hostHwnd);
            return hostHwnd;
        }
        rootHandle = cur;
        if (nextParent == 0 || nextParent == cur) {
            break;
        }
        cur = nextParent;
    }

    // Try direct DesktopWindowXamlSourceNative QI on the root ancestor
    if (rootHandle != 0) {
        HWND rootHwnd = NULL;
        uintptr_t contentId = 0;
        if (TryInspectXamlSource(rootHandle, &rootHwnd, &contentId) && rootHwnd != NULL) {
            AddOrUpdateXamlSource(rootHandle, rootHwnd, contentId);
            NodeTableSetHostHwnd(rootHandle, rootHwnd);
            NodeTableSetHostHwnd(handle, rootHwnd);
            return rootHwnd;
        }
    }

    if (!g_pXamlDiag) return NULL;

    // Tier 2: Resolve element -> IUIElement10::XamlRoot -> IXamlRoot::Content COM identity
    // and match against registered DesktopWindowXamlSource instances (works on Win11 22H2..26H2+).
    IInspectable_Local *pInsp = NULL;
    if (FAILED(g_pXamlDiag->GetIInspectableFromHandle(handle, &pInsp)) || !pInsp) {
        return NULL;
    }

    HWND matchedHwnd = NULL;
    WinRtSizeF rootSize = {0.0f, 0.0f};
    double rootScale = 0.0;
    bool hasRootMetrics = false;

    IUIElement10_Local *pElem10 = NULL;
    if (SUCCEEDED(pInsp->QueryInterface(IID_IUIElement10_Local, (void **)&pElem10)) && pElem10) {
        IInspectable_Local *pRootInsp = NULL;
        if (SUCCEEDED(pElem10->get_XamlRoot(&pRootInsp)) && pRootInsp) {
            IXamlRoot_Local *pRoot = NULL;
            if (SUCCEEDED(pRootInsp->QueryInterface(IID_IXamlRoot_Local, (void **)&pRoot)) && pRoot) {
                IInspectable_Local *pRootContent = NULL;
                uintptr_t elemContentId = 0;
                if (SUCCEEDED(pRoot->get_Content(&pRootContent)) && pRootContent) {
                    elemContentId = GetCanonicalIdentity(pRootContent);
                    pRootContent->Release();
                }

                if (elemContentId != 0) {
                    // First check cached contentId
                    for (int i = 0; i < g_xamlSourceCount; ++i) {
                        if (g_xamlSources[i].contentId == elemContentId &&
                            g_xamlSources[i].trayHwnd != NULL &&
                            IsWindow(g_xamlSources[i].trayHwnd)) {
                            matchedHwnd = g_xamlSources[i].trayHwnd;
                            break;
                        }
                    }
                    // Refresh live XamlSource content pointers if not matched yet
                    if (matchedHwnd == NULL) {
                        for (int i = 0; i < g_xamlSourceCount; ++i) {
                            HWND srcHwnd = NULL;
                            uintptr_t srcContentId = 0;
                            if (TryInspectXamlSource(g_xamlSources[i].handle, &srcHwnd, &srcContentId)) {
                                g_xamlSources[i].trayHwnd = srcHwnd;
                                g_xamlSources[i].contentId = srcContentId;
                                if (srcContentId == elemContentId && srcHwnd != NULL && IsWindow(srcHwnd)) {
                                    matchedHwnd = srcHwnd;
                                    break;
                                }
                            }
                        }
                    }
                }

                if (matchedHwnd == NULL) {
                    if (SUCCEEDED(pRoot->get_Size(&rootSize)) &&
                        SUCCEEDED(pRoot->get_RasterizationScale(&rootScale)) &&
                        rootSize.Width > 100.0f && rootSize.Height > 10.0f && rootScale > 0.1) {
                        hasRootMetrics = true;
                    }
                }
                pRoot->Release();
            }
            pRootInsp->Release();
        }
        pElem10->Release();
    }
    pInsp->Release();

    // Tier 3: Fallback physical pixel size match against live taskbar HWNDs (if unique)
    if (matchedHwnd == NULL && hasRootMetrics && cfg && cfg->entry_count > 0) {
        int physW = (int)(rootSize.Width * rootScale + 0.5);
        int physH = (int)(rootSize.Height * rootScale + 0.5);
        HWND uniqueCandidate = NULL;
        int matches = 0;
        for (uint32_t i = 0; i < cfg->entry_count; ++i) {
            HWND h = (HWND)(uintptr_t)cfg->entries[i].hwnd;
            RECT rc;
            if (h && IsWindow(h) && GetWindowRect(h, &rc)) {
                int w = rc.right - rc.left;
                int ht = rc.bottom - rc.top;
                int dw = w - physW; if (dw < 0) dw = -dw;
                int dh = ht - physH; if (dh < 0) dh = -dh;
                if (dw <= 4 && dh <= 4) {
                    uniqueCandidate = h;
                    ++matches;
                }
            }
        }
        if (matches == 1) {
            matchedHwnd = uniqueCandidate;
        }
    }

    if (matchedHwnd != NULL) {
        NodeTableSetHostHwnd(handle, matchedHwnd);
        if (rootHandle != 0) NodeTableSetHostHwnd(rootHandle, matchedHwnd);
    }
    return matchedHwnd;
}

enum ElementClass {
    CLASS_TASKBAR = 0,
    CLASS_PENDING = 1,
    CLASS_REJECT = 2,
};

struct ElementInspectResult {
    int opacityPropIdx;
    bool excludedBySource;
    bool hasActualW;
    bool hasActualH;
    double actualW;
    double actualH;
};

static bool ParseDoubleW(const wchar_t *s, double *outVal) {
    if (!s || !outVal) return false;
    while (*s == L' ' || *s == L'\t' || *s == L'\r' || *s == L'\n') ++s;
    if (!*s) return false;

    double sign = 1.0;
    if (*s == L'-') {
        sign = -1.0;
        ++s;
    } else if (*s == L'+') {
        ++s;
    }

    bool anyDigit = false;
    double val = 0.0;
    while (*s >= L'0' && *s <= L'9') {
        anyDigit = true;
        val = val * 10.0 + (double)(*s - L'0');
        ++s;
    }
    if (*s == L'.') {
        ++s;
        double scale = 0.1;
        while (*s >= L'0' && *s <= L'9') {
            anyDigit = true;
            val += (double)(*s - L'0') * scale;
            scale *= 0.1;
            ++s;
        }
    }
    if (!anyDigit) return false;
    *outVal = sign * val;
    return true;
}

static bool InspectElement(InstanceHandle handle, ElementInspectResult *out) {
    if (!out) return false;
    out->opacityPropIdx = -1;
    out->excludedBySource = false;
    out->hasActualW = false;
    out->hasActualH = false;
    out->actualW = 0.0;
    out->actualH = 0.0;

    if (!g_pVts || !handle) return false;
    unsigned int srcCount = 0;
    PropertyChainSource *pSources = NULL;
    unsigned int propCount = 0;
    PropertyChainValue *pProps = NULL;

    HRESULT hr = g_pVts->GetPropertyValuesChain(handle, &srcCount, &pSources, &propCount, &pProps);
    if (FAILED(hr)) return false;

    if (pSources) {
        for (unsigned int i = 0; i < srcCount; ++i) {
            if (!out->excludedBySource) {
                if (ContainsExcludedToken(pSources[i].TargetType) ||
                    ContainsExcludedToken(pSources[i].Name) ||
                    ContainsExcludedToken(pSources[i].SrcInfo.FileName)) {
                    out->excludedBySource = true;
                }
            }
            if (pSources[i].TargetType) SysFreeString(pSources[i].TargetType);
            if (pSources[i].Name) SysFreeString(pSources[i].Name);
            if (pSources[i].SrcInfo.FileName) SysFreeString(pSources[i].SrcInfo.FileName);
            if (pSources[i].SrcInfo.Hash) SysFreeString(pSources[i].SrcInfo.Hash);
        }
        CoTaskMemFree(pSources);
    }
    if (pProps) {
        for (unsigned int i = 0; i < propCount; ++i) {
            if (pProps[i].PropertyName) {
                if (out->opacityPropIdx < 0 && wcscmp(pProps[i].PropertyName, L"Opacity") == 0) {
                    out->opacityPropIdx = (int)pProps[i].Index;
                } else if (!out->hasActualW && wcscmp(pProps[i].PropertyName, L"ActualWidth") == 0 && pProps[i].Value) {
                    out->hasActualW = ParseDoubleW(pProps[i].Value, &out->actualW);
                } else if (!out->hasActualH && wcscmp(pProps[i].PropertyName, L"ActualHeight") == 0 && pProps[i].Value) {
                    out->hasActualH = ParseDoubleW(pProps[i].Value, &out->actualH);
                }
            }
            if (pProps[i].Type) SysFreeString(pProps[i].Type);
            if (pProps[i].DeclaringType) SysFreeString(pProps[i].DeclaringType);
            if (pProps[i].ValueType) SysFreeString(pProps[i].ValueType);
            if (pProps[i].ItemType) SysFreeString(pProps[i].ItemType);
            if (pProps[i].Value) SysFreeString(pProps[i].Value);
            if (pProps[i].PropertyName) SysFreeString(pProps[i].PropertyName);
        }
        CoTaskMemFree(pProps);
    }
    return true;
}

static ElementClass ClassifyElement(const ElementInspectResult &info) {
    if (info.excludedBySource) {
        return CLASS_REJECT;
    }
    if (info.hasActualW && info.hasActualH) {
        if (info.actualW <= 1.0 && info.actualH <= 1.0) {
            return CLASS_PENDING;
        }
        if (info.actualW >= 480.0 && info.actualH <= 120.0) {
            return CLASS_TASKBAR;
        }
        return CLASS_REJECT;
    }
    return CLASS_TASKBAR;
}

static void SetElementOpacityWithIndex(InstanceHandle handle, int propIdx, const wchar_t *opacityStr, bool restoreDefault) {
    if (!g_pVts || !handle || propIdx < 0) return;

    if (restoreDefault) {
        g_pVts->ClearProperty(handle, (unsigned int)propIdx);
        return;
    }

    BSTR bType = SysAllocString(L"Double");
    BSTR bVal = SysAllocString(opacityStr);
    InstanceHandle hVal = 0;
    if (SUCCEEDED(g_pVts->CreateInstance(bType, bVal, &hVal)) && hVal != 0) {
        g_pVts->SetProperty(handle, hVal, (unsigned int)propIdx);
    }
    SysFreeString(bType);
    SysFreeString(bVal);
}

static uint32_t LookupModeForHwnd(const AuroraSharedTaskbarConfig *cfg, HWND trayHwnd) {
    if (!cfg) return 0;
    if (trayHwnd != NULL && cfg->entry_count > 0) {
        uint64_t target = (uint64_t)(uintptr_t)trayHwnd;
        for (uint32_t i = 0; i < cfg->entry_count; ++i) {
            if (cfg->entries[i].hwnd == target) {
                return cfg->entries[i].mode;
            }
        }
    }
    return cfg->default_mode;
}

static void ComputeOpacityForMode(uint32_t mode, uint32_t showLine, bool *outRestoreFill, const wchar_t **outFillOpacity, bool *outRestoreStroke) {
    const wchar_t *fillOpacity = L"0.0";
    bool restoreFill = false;
    if (mode == 0) {
        fillOpacity = L"0.0";
    } else if (mode == 1) {
        fillOpacity = L"0.32";
    } else if (mode == 2) {
        fillOpacity = L"0.68";
    } else {
        restoreFill = true;
    }

    *outRestoreFill = restoreFill;
    *outFillOpacity = fillOpacity;
    *outRestoreStroke = (mode == 3) || (showLine != 0);
}

static void ApplyStateToHandleWithConfig(InstanceHandle handle, int propIdx, bool isStroke, HWND trayHwnd, const AuroraSharedTaskbarConfig *cfg) {
    uint32_t mode = LookupModeForHwnd(cfg, trayHwnd);
    bool restoreFill = false;
    const wchar_t *fillOpacity = L"0.0";
    bool restoreStroke = false;
    ComputeOpacityForMode(mode, cfg ? cfg->show_line : 0, &restoreFill, &fillOpacity, &restoreStroke);
    if (isStroke) {
        SetElementOpacityWithIndex(handle, propIdx, L"0.0", restoreStroke);
    } else {
        SetElementOpacityWithIndex(handle, propIdx, fillOpacity, restoreFill);
    }
}

static bool HasUnresolvedTrackedHandles() {
    for (int i = 0; i < g_bgFillCount; ++i) {
        if (g_bgFills[i].trayHwnd == NULL || !IsWindow(g_bgFills[i].trayHwnd)) return true;
    }
    for (int i = 0; i < g_bgStrokeCount; ++i) {
        if (g_bgStrokes[i].trayHwnd == NULL || !IsWindow(g_bgStrokes[i].trayHwnd)) return true;
    }
    return false;
}

static void ApplyCurrentStateToAll() {
    AuroraSharedTaskbarConfig cfg;
    ReadSharedSnapshot(&cfg);

    for (int i = g_bgFillCount - 1; i >= 0; --i) {
        ElementInspectResult info;
        if (InspectElement(g_bgFills[i].handle, &info)) {
            if (ClassifyElement(info) == CLASS_REJECT) {
                SetElementOpacityWithIndex(g_bgFills[i].handle, info.opacityPropIdx, L"0.0", true);
                RemoveHandle(g_bgFills, &g_bgFillCount, g_bgFills[i].handle);
                continue;
            }
            if (g_bgFills[i].trayHwnd == NULL || !IsWindow(g_bgFills[i].trayHwnd)) {
                g_bgFills[i].trayHwnd = ResolveTaskbarHwnd(g_bgFills[i].handle, &cfg);
            }
            ApplyStateToHandleWithConfig(g_bgFills[i].handle, info.opacityPropIdx, false, g_bgFills[i].trayHwnd, &cfg);
        }
    }
    for (int i = g_bgStrokeCount - 1; i >= 0; --i) {
        ElementInspectResult info;
        if (InspectElement(g_bgStrokes[i].handle, &info)) {
            if (ClassifyElement(info) == CLASS_REJECT) {
                SetElementOpacityWithIndex(g_bgStrokes[i].handle, info.opacityPropIdx, L"0.0", true);
                RemoveHandle(g_bgStrokes, &g_bgStrokeCount, g_bgStrokes[i].handle);
                continue;
            }
            if (g_bgStrokes[i].trayHwnd == NULL || !IsWindow(g_bgStrokes[i].trayHwnd)) {
                g_bgStrokes[i].trayHwnd = ResolveTaskbarHwnd(g_bgStrokes[i].handle, &cfg);
            }
            ApplyStateToHandleWithConfig(g_bgStrokes[i].handle, info.opacityPropIdx, true, g_bgStrokes[i].trayHwnd, &cfg);
        }
    }
}

static void ProcessPendingHandles() {
    if (g_pendingCount <= 0) return;
    AuroraSharedTaskbarConfig cfg;
    ReadSharedSnapshot(&cfg);

    for (int i = g_pendingCount - 1; i >= 0; --i) {
        PendingHandle item = g_pending[i];
        ElementInspectResult info;
        if (!InspectElement(item.handle, &info)) {
            g_pending[i] = g_pending[g_pendingCount - 1];
            --g_pendingCount;
            continue;
        }
        ElementClass cls = ClassifyElement(info);
        if (cls == CLASS_TASKBAR) {
            g_pending[i] = g_pending[g_pendingCount - 1];
            --g_pendingCount;
            HWND trayHwnd = ResolveTaskbarHwnd(item.handle, &cfg);
            if (item.isStroke) {
                AddHandle(g_bgStrokes, &g_bgStrokeCount, item.handle, trayHwnd);
            } else {
                AddHandle(g_bgFills, &g_bgFillCount, item.handle, trayHwnd);
            }
            ApplyStateToHandleWithConfig(item.handle, info.opacityPropIdx, item.isStroke, trayHwnd, &cfg);
        } else if (cls == CLASS_REJECT || item.retries >= 8) {
            g_pending[i] = g_pending[g_pendingCount - 1];
            --g_pendingCount;
        } else {
            g_pending[i].retries = item.retries + 1;
        }
    }
}

static VOID CALLBACK XamlUiPollTimerProc(HWND hwnd, UINT uMsg, UINT_PTR idEvent, DWORD dwTime) {
    ProcessPendingHandles();
    EnsureSharedMemory();
    if ((g_pShared && g_pShared->version != g_lastAppliedVersion) || HasUnresolvedTrackedHandles()) {
        ApplyCurrentStateToAll();
    }
}

class AuroraTaskbarTap : public IObjectWithSite, public IVisualTreeServiceCallback2_Local {
    volatile LONG m_refCount;
    IUnknown *m_pSite;

public:
    AuroraTaskbarTap() : m_refCount(1), m_pSite(NULL) {}
    virtual ~AuroraTaskbarTap() {
        if (m_pSite) m_pSite->Release();
    }

    // IUnknown
    STDMETHODIMP QueryInterface(REFIID riid, void **ppv) override {
        if (!ppv) return E_POINTER;
        if (IsEqualIID(riid, IID_IUnknown) || IsEqualIID(riid, IID_IObjectWithSite)) {
            *ppv = static_cast<IObjectWithSite *>(this);
        } else if (IsEqualIID(riid, IID_IVisualTreeServiceCallback_Local) ||
                   IsEqualIID(riid, IID_IVisualTreeServiceCallback2_Local)) {
            *ppv = static_cast<IVisualTreeServiceCallback2_Local *>(this);
        } else {
            *ppv = NULL;
            return E_NOINTERFACE;
        }
        AddRef();
        return S_OK;
    }

    STDMETHODIMP_(ULONG) AddRef() override {
        return InterlockedIncrement(&m_refCount);
    }

    STDMETHODIMP_(ULONG) Release() override {
        LONG c = InterlockedDecrement(&m_refCount);
        if (c == 0) delete this;
        return c;
    }

    // IObjectWithSite
    STDMETHODIMP SetSite(IUnknown *pUnkSite) override {
        if (m_pSite) {
            if (g_uiTimerId != 0) {
                KillTimer(NULL, g_uiTimerId);
                g_uiTimerId = 0;
            }
            if (g_pVts) {
                g_pVts->UnadviseVisualTreeChange(this);
                g_pVts->Release();
                g_pVts = NULL;
            }
            if (g_pXamlDiag) {
                g_pXamlDiag->Release();
                g_pXamlDiag = NULL;
            }
            g_bgFillCount = 0;
            g_bgStrokeCount = 0;
            g_pendingCount = 0;
            g_xamlSourceCount = 0;
            NodeTableClear();
            m_pSite->Release();
            m_pSite = NULL;
        }
        m_pSite = pUnkSite;
        if (m_pSite) {
            m_pSite->AddRef();
            m_pSite->QueryInterface(IID_IXamlDiagnostics_Local, (void **)&g_pXamlDiag);
            if (SUCCEEDED(m_pSite->QueryInterface(IID_IVisualTreeService_Local, (void **)&g_pVts)) && g_pVts) {
                EnsureSharedMemory();
                g_pVts->AdviseVisualTreeChange(this);
            }
        }
        return S_OK;
    }

    STDMETHODIMP GetSite(REFIID riid, void **ppvSite) override {
        if (!m_pSite) return E_FAIL;
        return m_pSite->QueryInterface(riid, ppvSite);
    }

    // IVisualTreeServiceCallback
    STDMETHODIMP OnVisualTreeChange(
        InstanceHandle parent,
        VisualElementReal element,
        VisualMutationType mutationType) override {
        if (g_uiTimerId == 0) {
            // Schedule lightweight 180ms poll directly on Explorer's XAML UI thread!
            g_uiTimerId = SetTimer(NULL, 0, 180, XamlUiPollTimerProc);
        }

        if (mutationType == Add) {
            uint8_t flags = ComputeNodeFlags(element.Type, element.Name);
            HWND hostHwnd = NULL;
            if ((flags & NODE_XAML_SOURCE) || parent == 0) {
                uintptr_t contentId = 0;
                if (TryInspectXamlSource(element.Handle, &hostHwnd, &contentId) && hostHwnd != NULL) {
                    flags |= NODE_XAML_SOURCE;
                    AddOrUpdateXamlSource(element.Handle, hostHwnd, contentId);
                }
            }
            NodeTablePut(element.Handle, parent, flags, hostHwnd);

            if ((flags & NODE_XAML_SOURCE) && hostHwnd != NULL && HasUnresolvedTrackedHandles()) {
                ApplyCurrentStateToAll();
            }

            if (element.Name && element.Type &&
                wcscmp(element.Type, L"Windows.UI.Xaml.Shapes.Rectangle") == 0) {
                bool isFill = (wcscmp(element.Name, L"BackgroundFill") == 0);
                bool isStroke = !isFill && (wcscmp(element.Name, L"BackgroundStroke") == 0);
                if ((isFill || isStroke) && !HasExcludedAncestor(parent)) {
                    ElementInspectResult info;
                    if (InspectElement(element.Handle, &info)) {
                        ElementClass cls = ClassifyElement(info);
                        if (cls == CLASS_TASKBAR) {
                            AuroraSharedTaskbarConfig cfg;
                            ReadSharedSnapshot(&cfg);
                            HWND trayHwnd = ResolveTaskbarHwnd(element.Handle, &cfg);
                            if (isFill) {
                                AddHandle(g_bgFills, &g_bgFillCount, element.Handle, trayHwnd);
                            } else {
                                AddHandle(g_bgStrokes, &g_bgStrokeCount, element.Handle, trayHwnd);
                            }
                            ApplyStateToHandleWithConfig(element.Handle, info.opacityPropIdx, isStroke, trayHwnd, &cfg);
                        } else if (cls == CLASS_PENDING) {
                            AddPending(element.Handle, isStroke);
                        }
                    }
                }
            }
        } else {
            NodeTableRemove(element.Handle);
            RemoveXamlSource(element.Handle);
            RemovePending(element.Handle);
            RemoveHandle(g_bgFills, &g_bgFillCount, element.Handle);
            RemoveHandle(g_bgStrokes, &g_bgStrokeCount, element.Handle);
        }
        return S_OK;
    }

    STDMETHODIMP OnElementStateChanged(
        InstanceHandle element,
        VisualElementState elementState,
        LPCWSTR context) override {
        return S_OK;
    }
};

class AuroraTapFactory : public IClassFactory {
public:
    STDMETHODIMP QueryInterface(REFIID riid, void **ppv) override {
        if (!ppv) return E_POINTER;
        if (IsEqualIID(riid, IID_IUnknown) || IsEqualIID(riid, IID_IClassFactory)) {
            *ppv = static_cast<IClassFactory *>(this);
            return S_OK;
        }
        *ppv = NULL;
        return E_NOINTERFACE;
    }
    STDMETHODIMP_(ULONG) AddRef() override { return 2; }
    STDMETHODIMP_(ULONG) Release() override { return 1; }

    STDMETHODIMP CreateInstance(IUnknown *pUnkOuter, REFIID riid, void **ppvObject) override {
        if (pUnkOuter) return CLASS_E_NOAGGREGATION;
        AuroraTaskbarTap *tap = new AuroraTaskbarTap();
        HRESULT hr = tap->QueryInterface(riid, ppvObject);
        tap->Release();
        return hr;
    }
    STDMETHODIMP LockServer(BOOL fLock) override { return S_OK; }
};

static AuroraTapFactory g_Factory;

extern "C" HRESULT STDAPICALLTYPE DllGetClassObject(REFCLSID rclsid, REFIID riid, LPVOID *ppv) {
    if (IsEqualCLSID(rclsid, CLSID_AuroraTaskbarTAP)) {
        return g_Factory.QueryInterface(riid, ppv);
    }
    return CLASS_E_CLASSNOTAVAILABLE;
}

extern "C" HRESULT STDAPICALLTYPE DllCanUnloadNow(void) {
    return S_FALSE;
}

BOOL APIENTRY DllMain(HMODULE hModule, DWORD ul_reason_for_call, LPVOID lpReserved) {
    if (ul_reason_for_call == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(hModule);
    }
    return TRUE;
}
