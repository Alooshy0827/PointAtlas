// All observations are reported in normalized, top-left-origin image coordinates.
#import <Foundation/Foundation.h>
#import <Vision/Vision.h>

static NSArray *box(CGRect b) {
    return @[@(b.origin.x), @(1-CGRectGetMaxY(b)), @(b.size.width), @(b.size.height)];
}

static NSArray *categories(VNImageRequestHandler *handler, CGRect region) {
    VNClassifyImageRequest *request = [VNClassifyImageRequest new];
    request.regionOfInterest = region;
    NSMutableArray *found = [NSMutableArray array];
    if (![handler performRequests:@[request] error:nil]) return nil;
    for (VNClassificationObservation *item in request.results) {
        if (item.confidence < .14 || found.count >= 20) break;
        [found addObject:@[item.identifier, @(item.confidence)]];
    }
    return found;
}

// Unlike scene classification, these detections have actual location evidence.
static BOOL addAnimals(VNImageRequestHandler *handler, NSMutableArray *regions) {
    VNRecognizeAnimalsRequest *animals = [VNRecognizeAnimalsRequest new];
    if (![handler performRequests:@[animals] error:nil]) return NO;
    for (VNRecognizedObjectObservation *obs in animals.results) {
        VNClassificationObservation *label = obs.labels.firstObject;
        if (label.confidence < .55) continue;
        NSString *species = label.identifier.lowercaseString;
        if ([species isEqualToString:@"cat"] || [species isEqualToString:@"dog"]) {
            [regions addObject:@{@"class":species, @"bbox":box(obs.boundingBox)}];
        }
    }
    if (@available(macOS 14.0, *)) {
        if (!regions.count) return YES;
        VNDetectAnimalBodyPoseRequest *poses = [VNDetectAnimalBodyPoseRequest new];
        if (![handler performRequests:@[poses] error:nil]) return NO;
        NSDictionary *parts = @{
            VNAnimalBodyPoseObservationJointNameLeftEye:@"eye",
            VNAnimalBodyPoseObservationJointNameRightEye:@"eye",
            VNAnimalBodyPoseObservationJointNameLeftEarTop:@"ear",
            VNAnimalBodyPoseObservationJointNameRightEarTop:@"ear",
            VNAnimalBodyPoseObservationJointNameLeftEarMiddle:@"ear",
            VNAnimalBodyPoseObservationJointNameRightEarMiddle:@"ear",
            VNAnimalBodyPoseObservationJointNameNose:@"nose"
        };
        for (VNAnimalBodyPoseObservation *pose in poses.results) {
            for (NSString *joint in parts) {
                VNRecognizedPoint *p = [pose recognizedPointForJointName:joint error:nil];
                if (p.confidence < .45) continue;
                CGRect patch = CGRectMake(p.location.x-.025, p.location.y-.025, .05, .05);
                patch = CGRectIntersection(patch, CGRectMake(0,0,1,1));
                if (!CGRectIsEmpty(patch)) [regions addObject:@{@"class":parts[joint], @"bbox":box(patch)}];
            }
        }
    }
    return YES;
}

static BOOL addFaces(VNImageRequestHandler *handler, NSMutableArray *regions) {
    VNDetectFaceLandmarksRequest *faces = [VNDetectFaceLandmarksRequest new];
    if (![handler performRequests:@[faces] error:nil]) return NO;
    for (VNFaceObservation *face in faces.results) {
        if (face.confidence < .55) continue;
        CGRect b = face.boundingBox;
        [regions addObject:@{@"class":@"face", @"bbox":box(b)}];
        VNFaceLandmarks2D *marks = face.landmarks;
        NSArray *parts = @[marks.leftEye ?: NSNull.null, marks.rightEye ?: NSNull.null,
                           marks.nose ?: NSNull.null, marks.outerLips ?: NSNull.null];
        NSArray *labels = @[@"eye", @"eye", @"nose", @"mouth"];
        for (NSUInteger i=0;i<parts.count;i++) {
            if (parts[i] == NSNull.null) continue;
            VNFaceLandmarkRegion2D *mark = parts[i];
            CGRect hull = CGRectNull;
            for (NSUInteger j=0; j<mark.pointCount; j++) {
                CGPoint p = mark.normalizedPoints[j];
                hull = CGRectUnion(hull, CGRectMake(b.origin.x + b.size.width*p.x,
                                                    b.origin.y + b.size.height*p.y, .001, .001));
            }
            if (!CGRectIsNull(hull)) {
                CGRect padded = CGRectInset(hull, -b.size.width*.045, -b.size.height*.025);
                CGRect clipped = CGRectIntersection(padded, CGRectMake(0,0,1,1));
                [regions addObject:@{@"class":labels[i], @"bbox":box(clipped)}];
            }
        }
    }
    return YES;
}

static NSDictionary *wholeObservations(VNImageRequestHandler *handler) {
    VNRecognizeTextRequest *request = [VNRecognizeTextRequest new];
    request.recognitionLanguages = @[@"zh-Hans", @"en-US"];
    request.recognitionLevel = VNRequestTextRecognitionLevelAccurate;
    request.usesLanguageCorrection = NO;
    NSMutableArray *lines = [NSMutableArray array];
    BOOL textOK = [handler performRequests:@[request] error:nil];
    if (textOK) {
        for (VNRecognizedTextObservation *observation in request.results) {
            VNRecognizedText *reading = [observation topCandidates:1].firstObject;
            if (!reading || reading.confidence < .29) continue;
            [lines addObject:@{@"text":reading.string, @"bbox":box(observation.boundingBox)}];
        }
    }
    NSMutableArray *regions = [NSMutableArray array];
    BOOL animalsOK = addAnimals(handler, regions);
    BOOL facesOK = addFaces(handler, regions);
    NSArray *scene = categories(handler, CGRectMake(0,0,1,1));
    return @{@"lines":lines, @"regions":regions, @"scene":scene ?: @[],
             @"whole_complete":@(textOK && animalsOK && facesOK && scene != nil),
             @"native_available":@(scene != nil || regions.count > 0)};
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        BOOL localOnly = argc == 7 && strcmp(argv[6], "local") == 0;
        if (argc != 6 && !localOnly) return 2;
        NSURL *url = [NSURL fileURLWithPath:[NSString stringWithUTF8String:argv[1]]];
        double x = atof(argv[2]), y = atof(argv[3]), w = atof(argv[4]), h = atof(argv[5]);
        VNImageRequestHandler *handler = [[VNImageRequestHandler alloc] initWithURL:url options:@{}];
        NSMutableDictionary *result = [NSMutableDictionary dictionary];
        if (!localOnly) [result addEntriesFromDictionary:wholeObservations(handler)];
        CGRect whole = CGRectMake(0,0,1,1);
        CGRect local = CGRectMake(x, 1-y-h, w, h);
        CGRect context = CGRectIntersection(CGRectInset(local, -w*.52, -h*.52), whole);
        NSArray *detail = categories(handler, local);
        NSArray *nearby = categories(handler, context);
        result[@"local"] = detail ?: @[];
        result[@"nearby"] = nearby ?: @[];
        result[@"native_available"] = @([result[@"native_available"] boolValue] || detail != nil || nearby != nil);
        NSData *json = [NSJSONSerialization dataWithJSONObject:result options:0 error:nil];
        if (!json) return 1;
        fwrite(json.bytes, 1, json.length, stdout);
    }
    return 0;
}
