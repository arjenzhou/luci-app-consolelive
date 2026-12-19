#import <UIKit/UIKit.h>

NS_ASSUME_NONNULL_BEGIN

/// Host adapter implemented by the approved iOS application using its authorized SDK.
/// Concrete SDK headers, enums and field names stay inside the approved host app.
@protocol CLDouyinHost <NSObject>

- (BOOL)isDouyinAuthorized;
- (void)requestDouyinLoginWithCompletion:(void (^)(BOOL authorized))completion;
- (void)startHardwareBroadcastWithTitle:(NSString *)title
                                   area:(NSString *)area
                             completion:(void (^)(NSString * _Nullable openRoomId,
                                                  NSString * _Nullable pushUrl,
                                                  NSError * _Nullable error))completion;
- (void)closeHardwareBroadcastWithRoomId:(NSString *)openRoomId
                              completion:(void (^)(NSError * _Nullable error))completion;

@end

/// Owned by the approved host app. Call all methods on the main queue.
@interface CLDouyinController : NSObject

- (nullable instancetype)initWithEndpoint:(NSURL *)appEndpoint
                                deviceKey:(NSString *)deviceKey
                                     host:(id<CLDouyinHost>)host
                                presenter:(UIViewController *)presenter
                                   status:(void (^)(NSString *message))status;
- (instancetype)init NS_UNAVAILABLE;
- (void)startPolling;
- (void)endCurrentBroadcast;
- (void)stopPolling;

@end
NS_ASSUME_NONNULL_END
