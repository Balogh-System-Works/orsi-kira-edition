"""The Kira edition takes text only. Attached files and images are refused before inference."""
from app.inference.attachments import AttachmentError, has_attachments


class LocalDocumentInputs:
    supports_attachment_inputs = False
    supports_local_document_inputs = False

    def require_text_messages(self, messages):
        if has_attachments(messages):
            raise AttachmentError("This edition does not support attachments.")
        from app.inference.local_images import has_image_inputs
        if has_image_inputs(messages) and getattr(self, "supports_local_image_inputs", False) is not True:
            raise AttachmentError("The selected local backend does not support image input.")
