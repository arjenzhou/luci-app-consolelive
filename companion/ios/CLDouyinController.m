#import "CLDouyinController.h"
#import <Security/Security.h>

// English keys remain readable if a host omits the optional strings table.
static NSString *CLText(NSString *key) {
    return [[NSBundle mainBundle] localizedStringForKey:key value:key table:@"ConsoleLive"];
}

typedef void (^CLReply)(NSDictionary *reply);

@interface CLNoRedirect : NSObject <NSURLSessionTaskDelegate>
@end
@implementation CLNoRedirect
- (void)URLSession:(NSURLSession *)session task:(NSURLSessionTask *)task
        willPerformHTTPRedirection:(NSHTTPURLResponse *)response newRequest:(NSURLRequest *)request
        completionHandler:(void (^)(NSURLRequest * _Nullable))completionHandler {
    completionHandler(nil);
}
@end

static NSString *CLString(id value) {
    return [value isKindOfClass:NSString.class] ? value : @"";
}

static NSString *CLClaim(void) {
    unsigned char bytes[32];
    if (SecRandomCopyBytes(kSecRandomDefault, sizeof(bytes), bytes) != errSecSuccess) return nil;
    NSMutableString *value = [NSMutableString stringWithCapacity:64];
    for (NSUInteger i = 0; i < sizeof(bytes); ++i) [value appendFormat:@"%02x", bytes[i]];
    return value;
}

@implementation CLDouyinController {
    __weak UIViewController *_presenter;
    __weak UIAlertController *_alert;
    id<CLDouyinHost> _host;
    NSURL *_endpoint, *_journal;
    NSURLSession *_session;
    NSString *_key, *_identifier, *_claim, *_room, *_address, *_title, *_area;
    NSTimer *_timer;
    void (^_status)(NSString *);
    BOOL _busy, _prompting, _closing, _closed, _finish, _uncertain;
    NSTimeInterval _contact;
}

- (instancetype)initWithEndpoint:(NSURL *)appEndpoint
                       deviceKey:(NSString *)deviceKey
                            host:(id<CLDouyinHost>)host
                       presenter:(UIViewController *)presenter
                          status:(void (^)(NSString *))status {
    NSCharacterSet *keys = [NSCharacterSet characterSetWithCharactersInString:
                            @"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._~-"];
    if (![appEndpoint.scheme.lowercaseString isEqual:@"https"] || !appEndpoint.host.length ||
        appEndpoint.user || appEndpoint.password || appEndpoint.query || appEndpoint.fragment ||
        ![appEndpoint.path hasSuffix:@"/v1/app"] || deviceKey.length < 32 || deviceKey.length > 256 ||
        [deviceKey rangeOfCharacterFromSet:keys.invertedSet].location != NSNotFound || !host || !status) return nil;
    self = [super init];
    if (!self) return nil;
    _host = host;
    _presenter = presenter;
    _endpoint = appEndpoint;
    _key = [deviceKey copy];
    _status = [status copy];
    NSURLSessionConfiguration *cfg = [NSURLSessionConfiguration ephemeralSessionConfiguration];
    cfg.timeoutIntervalForRequest = 6;
    cfg.timeoutIntervalForResource = 10;
    cfg.HTTPCookieStorage = nil;
    cfg.URLCache = nil;
    _session = [NSURLSession sessionWithConfiguration:cfg delegate:[CLNoRedirect new]
                                        delegateQueue:NSOperationQueue.mainQueue];
    NSURL *folder = [[NSFileManager defaultManager] URLForDirectory:NSApplicationSupportDirectory
                                                          inDomain:NSUserDomainMask appropriateForURL:nil
                                                            create:YES error:nil];
    if (!folder) return nil;
    _journal = [folder URLByAppendingPathComponent:@"ConsoleLive.owner"];
    if ([[NSFileManager defaultManager] fileExistsAtPath:_journal.path]) {
        NSDictionary *saved = [NSDictionary dictionaryWithContentsOfURL:_journal];
        _uncertain = [saved[@"uncertain"] boolValue];
        _closed = [saved[@"closed"] boolValue];
        NSString *room = CLString(saved[@"room"]);
        if (![CLString(saved[@"endpoint"]) isEqual:_endpoint.absoluteString] ||
            !CLString(saved[@"id"]).length || (_uncertain ? (room.length || _closed) : !room.length) ||
            !CLString(saved[@"claim"]).length) return nil;
        _identifier = saved[@"id"];
        _room = room.length ? room : nil;
        _claim = saved[@"claim"];
        _closing = _closed || _uncertain;
    }
    _contact = NSProcessInfo.processInfo.systemUptime;
    return self;
}

- (void)dealloc {
    [_timer invalidate];
    [_session invalidateAndCancel];
}

- (BOOL)saveOwner {
    // Never persist the stream URL, SDK login or device key.
    NSDictionary *record = @{@"id":_identifier, @"claim":_claim, @"room":_room ?: @"",
                             @"endpoint":_endpoint.absoluteString, @"closed":@(_closed),
                             @"uncertain":@(_uncertain)};
    NSData *bytes = [NSPropertyListSerialization dataWithPropertyList:record
                                       format:NSPropertyListBinaryFormat_v1_0 options:0 error:nil];
    if (![bytes writeToURL:_journal options:(NSDataWritingAtomic |
              NSDataWritingFileProtectionCompleteUntilFirstUserAuthentication) error:nil]) return NO;
    return [_journal setResourceValue:@YES forKey:NSURLIsExcludedFromBackupKey error:nil];
}

- (void)post:(NSString *)op fields:(NSDictionary *)fields done:(CLReply)done {
    NSMutableDictionary *data = [fields mutableCopy];
    data[@"op"] = op;
    NSString *identifier = _identifier;
    if (identifier) {
        data[@"id"] = identifier;
        data[@"claim"] = _claim;
    }
    NSMutableURLRequest *req = [NSMutableURLRequest requestWithURL:_endpoint];
    req.HTTPMethod = @"POST";
    [req setValue:@"application/json" forHTTPHeaderField:@"Content-Type"];
    [req setValue:[@"Bearer " stringByAppendingString:_key] forHTTPHeaderField:@"Authorization"];
    req.HTTPBody = [NSJSONSerialization dataWithJSONObject:data options:0 error:nil];
    [[_session dataTaskWithRequest:req completionHandler:^(NSData *raw, NSURLResponse *reply, NSError *error) {
        NSDictionary *result = nil;
        if (!error && raw.length <= 65536 && [(NSHTTPURLResponse *)reply statusCode] == 200) {
            id obj = [NSJSONSerialization JSONObjectWithData:raw options:0 error:nil];
            if ([obj isKindOfClass:NSDictionary.class] && [obj[@"ok"] isEqual:@YES] &&
                (!identifier || [identifier isEqual:obj[@"id"]])) result = obj;
        }
        done(result);
    }] resume];
}

- (void)startPolling {
    if (_timer) return;
    _finish = NO;
    __weak typeof(self) weakSelf = self;
    _timer = [NSTimer scheduledTimerWithTimeInterval:3 repeats:YES block:^(NSTimer *timer) {
        [weakSelf tick];
    }];
    [self tick];
}

- (void)endCurrentBroadcast {
    if (!_identifier) return;
    _closing = YES;
    [self tick];
}

- (void)stopPolling {
    _finish = YES;
    if (_identifier) {
        [self endCurrentBroadcast];
    } else {
        [_timer invalidate];
        _timer = nil;
    }
}

- (void)resetJob {
    if (_identifier && [[NSFileManager defaultManager] fileExistsAtPath:_journal.path] &&
        ![[NSFileManager defaultManager] removeItemAtURL:_journal error:nil]) {
        _busy = NO;
        _status(CLText(@"Could not clear the end record. Check local storage"));
        return;
    }
    _room = _address = _identifier = _claim = _title = _area = nil;
    _busy = _closing = _closed = _uncertain = NO;
    if (_finish) [self stopPolling];
}

- (void)reportEnd {
    NSString *op = _uncertain ? @"uncertain" : @"ended";
    [self post:op fields:@{@"room_id":_room ?: @""} done:^(NSDictionary *r) {
        if ([r[@"state"] isEqual:op] || [r[@"state"] isEqual:@"expired"]) {
            if (self->_uncertain) self->_status(CLText(@"Check Douyin to see whether the broadcast started"));
            else self->_status(self->_room ? CLText(@"Broadcast ended") : CLText(@"Streaming has not started"));
            [self resetJob];
        } else {
            self->_status(CLText(@"End result not delivered. Retrying"));
            self->_busy = NO;
        }
    }];
}

- (void)closeOwnedRoom {
    _address = nil;
    _closing = YES;
    if (_closed || !_room) {
        [self reportEnd];
        return;
    }
    [_host closeHardwareBroadcastWithRoomId:_room completion:^(NSError *error) {
        dispatch_async(dispatch_get_main_queue(), ^{
            if (error) {
                self->_status(CLText(@"Could not end the broadcast. Check the channel while the app retries"));
                self->_busy = NO;
            } else {
                self->_closed = YES;
                [self saveOwner];
                [self reportEnd];
            }
        });
    }];
}

- (void)watchRoom {
    NSString *op = _address ? @"started" : @"status";
    NSDictionary *fields = _address ? @{@"room_id":_room, @"push_url":_address} : @{};
    [self post:op fields:fields done:^(NSDictionary *r) {
        NSTimeInterval now = NSProcessInfo.processInfo.systemUptime;
        if (!r) {
            self->_status(CLText(@"Cannot reach the callback service"));
            if (now - self->_contact >= 70) self->_closing = YES;
        } else {
            self->_contact = now;
            if ([r[@"state"] isEqual:@"live"] || [r[@"state"] isEqual:@"ready"]) {
                self->_address = nil;
                self->_status([r[@"state"] isEqual:@"live"] ? CLText(@"The router received the URL") : CLText(@"Waiting for the router to receive the URL"));
            } else {
                self->_closing = YES;
            }
        }
        if (self->_closing) [self closeOwnedRoom];
        else self->_busy = NO;
    }];
}

- (void)launch {
    // Check again after the user returns from login. A cancelled or expired
    // request must not create a room, even when login itself was successful.
    [self post:@"status" fields:@{} done:^(NSDictionary *r) {
        if (self->_closing || ![r[@"state"] isEqual:@"claimed"]) {
            [self closeOwnedRoom];
            return;
        }
        self->_uncertain = YES;
        if (![self saveOwner]) {
            self->_uncertain = NO;
            self->_status(CLText(@"Could not save the request. Broadcast canceled"));
            [self closeOwnedRoom];
            return;
        }
        [self->_host startHardwareBroadcastWithTitle:self->_title ?: @""
                                                area:self->_area ?: @""
                                          completion:^(NSString *openRoomId, NSString *pushUrl, NSError *error) {
            dispatch_async(dispatch_get_main_queue(), ^{
                NSString *room = CLString(openRoomId);
                NSString *address = CLString(pushUrl);
                if (error || !room.length) {
                    self->_uncertain = YES;
                    self->_status(CLText(@"No broadcast result received. Check Douyin"));
                    [self closeOwnedRoom];
                    return;
                }
                self->_room = room;
                self->_uncertain = NO;
                self->_contact = NSProcessInfo.processInfo.systemUptime;
                if (![self saveOwner] || self->_closing || !address.length) {
                    [self closeOwnedRoom];
                    return;
                }
                self->_address = address;
                [self watchRoom];
            });
        }];
    }];
}

- (void)authorize {
    [self post:@"claim" fields:@{} done:^(NSDictionary *r) {
        if (!r) {
            // Release our own claim if its reply was lost. Never repeat a
            // start or release a claim belonging to another device.
            self->_status(CLText(@"Could not confirm the assigned task. Broadcast canceled"));
            [self post:@"reject" fields:@{} done:^(NSDictionary *reply) { [self resetJob]; }];
        } else if (![r[@"state"] isEqual:@"claimed"]) {
            self->_status(CLText(@"Broadcast request expired or was accepted by another device"));
            [self resetJob];
        } else if (self->_closing) {
            [self closeOwnedRoom];
        } else if ([self->_host isDouyinAuthorized]) {
            [self launch];
        } else {
            [self->_host requestDouyinLoginWithCompletion:^(BOOL authorized) {
                dispatch_async(dispatch_get_main_queue(), ^{
                    if (authorized && [self->_host isDouyinAuthorized] && !self->_closing) [self launch];
                    else [self closeOwnedRoom];
                });
            }];
        }
    }];
}

// A login request never populates _identifier or enters the live-job path.
- (void)finishLogin:(NSString *)request approved:(BOOL)approved {
    if (_finish || _identifier) {
        _busy = NO;
        return;
    }
    [self post:@"login_result" fields:@{@"id": request, @"authorized": @(approved)}
           done:^(NSDictionary *r) {
        self->_busy = NO;
        if (![r[@"id"] isEqual:request] ||
            ![r[@"state"] isEqual:(approved ? @"ready" : @"denied")])
            self->_status(CLText(@"Sign-in unconfirmed. Check the router"));
        else self->_status(approved ? CLText(@"Douyin sign-in confirmed. No broadcast started") : CLText(@"Sign-in request declined"));
    }];
}

- (void)loginOnly:(NSString *)request {
    if ([_host isDouyinAuthorized]) {
        [self finishLogin:request approved:YES];
        return;
    }
    [_host requestDouyinLoginWithCompletion:^(BOOL authorized) {
        dispatch_async(dispatch_get_main_queue(), ^{
            [self finishLogin:request approved:(authorized && [self->_host isDouyinAuthorized])];
        });
    }];
}

- (void)offer:(NSDictionary *)job loginOnly:(BOOL)loginOnly {
    UIViewController *vc = _presenter;
    if (![job isKindOfClass:NSDictionary.class] || !CLString(job[@"id"]).length ||
        !vc.viewIfLoaded.window || vc.presentedViewController || _finish) {
        _busy = NO;
        return;
    }
    NSString *label = CLString(job[@"label"]);
    NSString *msg;
    if (loginOnly) {
        msg = [NSString stringWithFormat:CLText(@"Device  %@\n\nOnly sign in and send the result to the paired router. This will not start a broadcast or request a streaming URL."), label];
    } else {
        NSMutableArray *lines = [NSMutableArray arrayWithObject:
                                 [NSString stringWithFormat:CLText(@"Destination  %@"), label]];
        NSString *title = CLString(job[@"title"]), *area = CLString(job[@"area"]);
        if (title.length) [lines addObject:[NSString stringWithFormat:CLText(@"Preset title  %@"), title]];
        if (area.length) [lines addObject:[NSString stringWithFormat:CLText(@"Category  %@"), area]];
        [lines addObject:@""];
        [lines addObject:CLText(@"If you confirm, the app will request a streaming URL for this broadcast and send it to the paired router. Keep the app online.")];
        msg = [lines componentsJoinedByString:@"\n"];
    }
    NSString *heading = loginOnly ? CLText(@"Confirm Douyin sign-in?") : CLText(@"Allow the router to stream to Douyin?");
    UIAlertController *alert = [UIAlertController alertControllerWithTitle:heading
                                 message:msg preferredStyle:UIAlertControllerStyleAlert];
    for (NSNumber *approve in @[@NO, @YES]) {
        NSString *accept = loginOnly ? CLText(@"Confirm sign-in") : CLText(@"Allow this broadcast");
        UIAlertAction *button = [UIAlertAction actionWithTitle:approve.boolValue ? accept : CLText(@"Decline")
                  style:approve.boolValue ? UIAlertActionStyleDefault : UIAlertActionStyleCancel
                  handler:^(UIAlertAction *action) {
            self->_prompting = NO;
            self->_alert = nil;
            if (loginOnly) {
                if (self->_finish) self->_busy = NO;
                else if (approve.boolValue) [self loginOnly:job[@"id"]];
                else [self finishLogin:job[@"id"] approved:NO];
                return;
            }
            self->_claim = CLClaim();
            if (self->_finish || !self->_claim) {
                self->_busy = NO;
                return;
            }
            self->_identifier = job[@"id"];
            self->_title = CLString(job[@"title"]);
            self->_area = CLString(job[@"area"]);
            if (approve.boolValue) [self authorize];
            else [self post:@"reject" fields:@{} done:^(NSDictionary *r) { [self resetJob]; }];
        }];
        [alert addAction:button];
    }
    _prompting = YES;
    _alert = alert;
    [vc presentViewController:alert animated:YES completion:nil];
}

- (void)tick {
    if (_prompting && !_alert) {
        _prompting = NO;
        _busy = NO;
    }
    if (_busy) return;
    _busy = YES;
    if (_closing) [self closeOwnedRoom];
    else if (_room) [self watchRoom];
    else if (!_finish && UIApplication.sharedApplication.applicationState == UIApplicationStateActive) {
        [self post:@"list" fields:@{@"can_login": @YES} done:^(NSDictionary *r) {
            NSArray *logins = r[@"logins"];
            BOOL loginOnly = [logins isKindOfClass:NSArray.class] && logins.count > 0;
            NSArray *jobs = loginOnly ? logins : r[@"jobs"];
            if (!r) self->_status(CLText(@"Callback service unavailable. Check the network or device key"));
            [self offer:([jobs isKindOfClass:NSArray.class] ? jobs.firstObject : nil) loginOnly:loginOnly];
        }];
    } else _busy = NO;
}
@end
