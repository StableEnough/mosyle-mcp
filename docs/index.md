# Mosyle MCP

Connect an MCP client to the [Mosyle Business API](https://business.mosyle.com/) to
query Apple device inventory and manage devices and users.

- [Agent setup](agent-setup.md): configure a client without pasting Mosyle credentials into chat.
- [API notes](api-notes.md): review supported operations, request shapes, and documented limitations.
- [GitHub README](https://github.com/StableEnough/mosyle-mcp#readme): see the tool list and manual client configuration.

Start with the read-only `mosyle_status` tool to check configuration. To verify
API access, follow it with `list_device_groups`. Destructive actions require
confirmation; see the README for details.
