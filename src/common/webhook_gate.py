"""The way into webhook.py, which is only loaded on a board with a registered webhook.

webhook.py takes about 5 KB of RAM.  Everything that raises an event goes
through this small module, so a board without a webhook never loads it.
"""

# Whether a webhook is registered: None until FRAM has been asked.  webhook.py
# keeps it up to date when a webhook is registered or cleared.
_webhook_registered = None


def webhook_registered():
    """True when the owner has registered a webhook.

    Every webhook event goes through this first, so a board without a webhook
    never loads webhook.py: the answer is one marker byte of FRAM, read once.
    """
    global _webhook_registered
    if _webhook_registered is None:
        try:
            import SPI_Store as fram
            from SPI_DataStore import memory_map

            # 0x57 marks an https:// webhook, 0x58 an http:// one
            _webhook_registered = fram.read(memory_map["webhook"]["start"], 1)[0] in (0x57, 0x58)
        except Exception:
            _webhook_registered = False
    return _webhook_registered


def call_webhook(name, *args):
    """Call the function ``name`` of webhook.py, if there is a registered webhook."""
    if webhook_registered():
        import webhook

        getattr(webhook, name)(*args)


def push_webhook(message_type, data=None):
    """Queue an event for the registered webhook, if there is one."""
    call_webhook("send", message_type, data)


def push_webhook_boot():
    """Tell the registered webhook, if there is one, that the board has started."""
    call_webhook("booted")
