#import <Cocoa/Cocoa.h>
#include <libgen.h>
#include <mach-o/dyld.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

@interface PopgunLauncherDelegate : NSObject <NSApplicationDelegate> {
    int _argc;
    char **_argv;
    BOOL _launched;
    NSString *_pendingURL;
}
- (instancetype)initWithArgc:(int)argc argv:(char **)argv;
- (void)execGodot;
@end

@implementation PopgunLauncherDelegate

- (instancetype)initWithArgc:(int)argc argv:(char **)argv {
    self = [super init];
    if (self) {
        _argc = argc;
        _argv = argv;
    }
    return self;
}

- (void)application:(NSApplication *)application openURLs:(NSArray<NSURL *> *)urls {
    (void)application;
    for (NSURL *url in urls) {
        NSString *s = [url absoluteString];
        NSString *scheme = [[url scheme] lowercaseString];
        if (s != nil && scheme != nil &&
            ([scheme isEqualToString:@"popgun"] || [scheme hasPrefix:@"popgun-"])) {
            _pendingURL = [s copy];
            break;
        }
    }
    [self execGodot];
}

- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    (void)notification;
    if (_pendingURL != nil) {
        [self execGodot];
        return;
    }
    // LaunchServices may deliver openURLs right after applicationDidFinishLaunching.
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(80 * NSEC_PER_MSEC)),
                   dispatch_get_main_queue(), ^{
        [self execGodot];
    });
}

- (void)execGodot {
    if (_launched) {
        return;
    }
    _launched = YES;

    uint32_t size = 0;
    _NSGetExecutablePath(NULL, &size);
    char *exePath = (char *)malloc(size + 1);
    if (!exePath || _NSGetExecutablePath(exePath, &size) != 0) {
        _exit(1);
    }

    size_t binLen = strlen(exePath) + 5;
    char *binPath = (char *)malloc(binLen);
    if (!binPath) {
        _exit(1);
    }
    snprintf(binPath, binLen, "%s.bin", exePath);

#ifdef POPGUN_UNREAL_WINDOWED
    int extra = (_pendingURL != nil) ? 1 : 0;
    BOOL hasModeFlag = NO;
    for (int i = 1; i < _argc; i++) {
        if (strcasecmp(_argv[i], "-windowed") == 0 || strcasecmp(_argv[i], "-fullscreen") == 0) {
            hasModeFlag = YES;
            break;
        }
    }
    int unrealExtra = hasModeFlag ? 0 : 3;
#else
    int extra = (_pendingURL != nil) ? 2 : 0;
    int unrealExtra = 0;
#endif
    char **newArgv = (char **)calloc((size_t)(_argc + unrealExtra + extra + 1), sizeof(char *));
    if (!newArgv) {
        _exit(1);
    }
    int out = 0;
    newArgv[out++] = binPath;
#ifdef POPGUN_UNREAL_WINDOWED
    if (!hasModeFlag) {
        newArgv[out++] = "-windowed";
        newArgv[out++] = "-ResX=1280";
        newArgv[out++] = "-ResY=720";
    }
#endif
    for (int i = 1; i < _argc; i++) {
        newArgv[out++] = _argv[i];
    }
#ifdef POPGUN_UNREAL_WINDOWED
    // Pass as a '-' switch so Unreal's UGameEngine::Init does not treat the URI
    // as a bare IpNetDriver Browse URL (which causes a 20s PendingNetDriver hang).
    if (_pendingURL != nil) {
        NSString *flag = [NSString stringWithFormat:@"-popgun-url=%@", _pendingURL];
        newArgv[out++] = strdup([flag UTF8String]);
    }
#else
    if (_pendingURL != nil) {
        newArgv[out++] = "--";
        newArgv[out++] = strdup([_pendingURL UTF8String]);
    }
#endif
    newArgv[out] = NULL;

    execv(binPath, newArgv);
    _exit(127);
}

@end

int main(int argc, char *argv[]) {
    @autoreleasepool {
        NSApplication *app = [NSApplication sharedApplication];
        PopgunLauncherDelegate *delegate =
            [[PopgunLauncherDelegate alloc] initWithArgc:argc argv:argv];
        [app setDelegate:delegate];
        [app run];
    }
    return 0;
}
