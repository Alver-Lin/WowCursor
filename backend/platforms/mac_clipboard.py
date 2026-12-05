from pathlib import Path

from AppKit import (NSBitmapImageRep, NSBitmapImageFileTypePNG, NSPasteboard,
                    NSPasteboardItem, NSPasteboardTypeFileURL, NSPasteboardTypePNG, NSPasteboardTypeString,
                    NSPasteboardTypeTIFF, NSPasteboardURLReadingFileURLsOnlyKey)
from Foundation import NSData, NSURL
import objc

from ..clipboard import Clip, MAX_BYTES, MAX_FILES


class MacClipboard:
    def __init__(self, board=None):
        self.board = board if board is not None else NSPasteboard.generalPasteboard()

    def version(self):
        return self.board.changeCount()

    def read(self):
        with objc.autorelease_pool():
            if hasattr(self.board, "accessBehavior") and self.board.accessBehavior() == 3:
                raise ValueError("请在 macOS 系统设置中允许 WowCursor 读取剪贴板。")
            types = self.board.types() or ()
            if NSPasteboardTypeFileURL in types:
                urls = self.board.readObjectsForClasses_options_([NSURL], {NSPasteboardURLReadingFileURLsOnlyKey: True})
                if urls and len(urls) <= MAX_FILES and all(url.isFileURL() for url in urls):
                    return Clip("files", [Path(str(url.path())) for url in urls])
                raise ValueError("请选择最多 64 个本地文件。")
            for fmt in (NSPasteboardTypePNG, NSPasteboardTypeTIFF):
                if fmt in types:
                    data = self.board.dataForType_(fmt)
                    if data is None:
                        return None
                    if data.length() > MAX_BYTES:
                        raise ValueError("图片超过剪贴板同步上限。")
                    if fmt == NSPasteboardTypeTIFF:
                        image = NSBitmapImageRep.imageRepWithData_(data)
                        if image is None:
                            return None
                        data = image.representationUsingType_properties_(NSBitmapImageFileTypePNG, {})
                    return Clip("png", bytes(data)) if data is not None else None
            if NSPasteboardTypeString in types:
                value = self.board.stringForType_(NSPasteboardTypeString)
                if value is not None:
                    return Clip("text", str(value).encode("utf-8"))
        return None

    def write(self, clip, expected):
        with objc.autorelease_pool():
            if clip.kind == "files":
                objects = [NSURL.fileURLWithPath_(str(p)) for p in clip.data]
            else:
                item = NSPasteboardItem.alloc().init()
                if clip.kind == "png":
                    if not clip.data.startswith(b"\x89PNG\r\n\x1a\n"):
                        raise ValueError("图片格式无效。")
                    data = NSData.dataWithBytes_length_(clip.data, len(clip.data))
                    accepted = item.setData_forType_(data, NSPasteboardTypePNG)
                else:
                    accepted = item.setString_forType_(clip.data.decode("utf-8"), NSPasteboardTypeString)
                if not accepted:
                    raise ValueError("无法创建剪贴板内容。")
                objects = [item]
            if self.version() != expected:
                return None
            revision = self.board.clearContents()
            if not self.board.writeObjects_(objects):
                raise OSError("Pasteboard busy")
            return revision
