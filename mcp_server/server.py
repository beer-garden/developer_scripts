# server.py
import json
import logging
import os
from dataclasses import field, make_dataclass
from pathlib import Path
from typing import Literal, TypeAlias

import uvicorn
from brewtils import EasyClient, SystemClient
from brewtils.schema_parser import SchemaParser
from fastmcp import FastMCP
from fastmcp.server.auth import AuthCheck, AuthContext
from fastmcp.server.dependencies import get_http_headers
from fastmcp.skills.provider import SkillsDirectoryProvider
from fastmcp.tools import Tool
from fastmcp.tools.tool_transform import ArgTransform
from fastmcp.utilities.logging import get_logger
from mcp.types import ToolAnnotations

logging.basicConfig(level=logging.INFO)
logger = get_logger("bg_fastmpc")

# Initialize FastMCP
mcp = FastMCP(
    name="MCP_Beergarden",
    providers=[
        SkillsDirectoryProvider(
            roots=Path("skills"),
            reload=True,
        )
    ],
)

bg_connection_args = {
    "bg_host": os.environ.get("MCP_BG_HOST", "localhost"),
    "bg_port": int(os.environ.get("MCP_BG_PORT", 2337)),
    "ssl_enabled": os.environ.get("MCP_BG_SSL", "false").lower() == "true",
}

bg_url_prefix = os.environ.get("MCP_BG_URL_PREFIX", None)
if bg_url_prefix and bg_url_prefix != "":
    bg_connection_args["bg_url_prefix"] = bg_url_prefix

ca_cert = os.environ.get("MCP_BG_CA_CERT", None)
if ca_cert and ca_cert != "":
    bg_connection_args["ca_cert"] = ca_cert

client_cert = os.environ.get("MCP_BG_CLIENT_CERT", None)
if client_cert and client_cert != "":
    bg_connection_args["client_cert"] = client_cert

client_key = os.environ.get("MCP_BG_CLIENT_KEY", None)
if client_key and client_key != "":
    bg_connection_args["client_key"] = client_key

auth_user_header = os.environ.get("BG_USERNAME_HEADER", None)
auth_user_roles_header = os.environ.get("BG_USER_ROLES", None)

tags = []
for bg_tag in os.environ.get("MCP_BG_TAGS", "").split(","):
    if bg_tag != "":
        tags.append(bg_tag)

bg_whitelist = os.environ.get("MCP_BG_WHITELIST", "whitelist.json")

whitelist_options = None
valid_whitelist_keys = [
    "namespace",
    "system_name",
    "system_version",
    "instance_name",
    "command",
]

if bg_whitelist:
    whitelist_path = Path(bg_whitelist)

    if whitelist_path.is_file():
        with open(whitelist_path, "r") as file:
            whitelist_json = json.load(file)
            if "whitelist" in whitelist_json and isinstance(
                whitelist_json["whitelist"], list
            ):
                whitelist_options = whitelist_json["whitelist"]
    else:
        logger.error(f"Failed to load white list commands at {bg_whitelist}")


def require_proxied_role(*required_roles: str) -> AuthCheck:
    """Factory that checks for required roles in a proxy-injected header."""

    def check(ctx: AuthContext) -> bool:

        # If Headers or no roles set, skip auth check
        if len(required_roles) == 0 or auth_user_roles_header is None:
            return True

        headers = get_http_headers(include_all=True)
        # HTTP headers from get_http_headers() are lowercase
        raw_roles = headers.get(auth_user_roles_header, "")

        # Parse comma-separated (or space-separated) roles
        user_roles = {r.strip() for r in raw_roles.split(",") if r.strip()}
        return any(role in user_roles for role in required_roles)

    return check


def run_cmd(
    namespace: str,
    system_name: str,
    instance_name: str,
    system_version: str,
    command_name: str,
    parameters: dict,
):
    logger.info(
        f"Ran {namespace}-{system_name}-{instance_name}-{system_version}-{command_name}"
    )
    request = getattr(
        SystemClient(
            system_name=system_name,
            system_namespace=namespace,
            default_instance=instance_name,
            **bg_connection_args,
        ),
        command_name,
    )(_blocking=True, _comment="Generated via MCP Server", **parameters)

    if hasattr(request, "error_message") and request.error_message is not None:
        return request.error_message

    if hasattr(request, "output") and request.output is not None:
        return request.output

    if hasattr(request, "status") and request.status == "SUCCESS":
        return ""

    return request


def parameter_type_mapping(parameter_type: str):

    if parameter_type == "String":
        return str
    if parameter_type == "Integer":
        return int
    if parameter_type == "Float":
        return float
    if parameter_type == "Boolean":
        return bool
    if parameter_type == "Date":
        return int
    if parameter_type == "DateTime":
        return int
    return dict


def generate_commands():
    client = EasyClient(**bg_connection_args)
    systems = client.find_systems()

    for system in systems:
        for instance in system.instances:
            for command in system.commands:

                if (whitelist_options and len(whitelist_options) > 0) or (
                    tags and len(tags) > 0
                ):
                    include = False

                    auth_roles = []
                    all_roles = False
                    # Check Tags
                    if (
                        tags
                        and len(tags) > 0
                        and command.tags
                        and len(command.tags) > 0
                    ):
                        for tag in command.tags:
                            if tag in tags:
                                include = True

                    if not include and whitelist_options and len(whitelist_options) > 0:
                        for option in whitelist_options:

                            # Verify at least one required field is set
                            if any(key in option for key in valid_whitelist_keys):
                                if (
                                    "namespace" not in option
                                    or len(option["namespace"]) == 0
                                    or option["namespace"] == system.namespace
                                ):
                                    if (
                                        "system_name" not in option
                                        or len(option["system_name"]) == 0
                                        or option["system_name"] == system.name
                                    ):
                                        if (
                                            "system_version" not in option
                                            or len(option["system_version"]) == 0
                                            or option["system_version"]
                                            == system.version
                                        ):
                                            if (
                                                "instance_name" not in option
                                                or len(option["instance_name"]) == 0
                                                or option["instance_name"]
                                                == instance.name
                                            ):
                                                if (
                                                    "command" not in option
                                                    or len(option["command"]) == 0
                                                    or option["command"] == command.name
                                                ):
                                                    include = True

                                                    if (
                                                        not all_roles
                                                        and "roles" in option
                                                        and len(option["roles"]) > 0
                                                    ):
                                                        for role in option["roles"]:
                                                            auth_roles.append(role)
                                                    else:
                                                        all_roles = True

                else:
                    include = True

                if include:

                    if all_roles:
                        # Reset roles to empty to support wildcard
                        auth_roles = []

                    inputs = []
                    for parameter in command.parameters:
                        if parameter.default:
                            # Must setup default_factory for list and dict types
                            if isinstance(parameter.default, (list, dict)):
                                parameter.default = field(
                                    default_factory=parameter.default
                                )
                            inputs.append(
                                (
                                    parameter.key,
                                    parameter_type_mapping(parameter.type),
                                    parameter.default,
                                )
                            )
                        else:
                            inputs.append(
                                (parameter.key, parameter_type_mapping(parameter.type))
                            )

                    # Sort inputs by tuple length to push parameters with defaults to end of list
                    inputs.sort(key=len)

                    logger.info(
                        f"Loading {system.namespace}-{system.name}-{instance.name}-{system.version}-{command.name}:: Roles={auth_roles}"
                    )

                    tool_name = f"{system.namespace}-{system.name}-{instance.name if instance.name != 'default' else ''}-{system.version}_{command.name}"

                    if len(tool_name) > 64:
                        tool_name = f"{system.namespace}-{system.name[10:]}-{instance.name if instance.name != 'default' else ''}-{system.version}_{command.name}"

                    if len(tool_name) > 64:
                        tool_name = f"{system.namespace}-{system.name[10:]}-{instance.name[10:] if instance.name != 'default' else ''}-{system.version}_{command.name}"

                    new_tool = Tool.from_tool(
                        tool=run_cmd,
                        name=tool_name,
                        title=(
                            command.display_name
                            if command.display_name
                            else command.name
                        ),
                        description=f"Namespace={system.namespace} System={system.name} Version={system.version} Instance={instance.name} Description={command.description}",
                        meta={
                            "generated": True,
                            "garden": system.garden_name,
                            "namespace": system.namespace,
                            "system": system.name,
                            "version": system.version,
                            "instance": instance.name,
                            "command": command.name,
                        },
                        tags=[command.tags],
                        annotations=ToolAnnotations(
                            # Info/Temp are PLAN, Action are DO
                            readOnlyHint=command.command_type in ["INFO", "TEMP"],
                            # Shows that it depends on other systems to be online
                            openWorldHint=len(getattr(system, "requires", [])) > 0,
                        ),
                        transform_args={
                            # Set from looped system
                            "namespace": ArgTransform(
                                hide=True, default=system.namespace
                            ),
                            "system_name": ArgTransform(hide=True, default=system.name),
                            "system_version": ArgTransform(
                                hide=True, default=system.version
                            ),
                            "instance_name": ArgTransform(
                                hide=True, default=instance.name
                            ),
                            "command_name": ArgTransform(
                                hide=True, default=command.name
                            ),
                            # Override a default schema
                            "parameters": ArgTransform(
                                type=make_dataclass("Parameters", inputs)
                            ),
                        },
                    )
                    if len(auth_roles) > 0:
                        new_tool.auth = require_proxied_role(*auth_roles)

                    mcp.add_tool(new_tool)


generate_commands()

# Define the allowed values
RequestFields: TypeAlias = Literal[
    "system" "system_version",
    "instance_name",
    "command",
    "command_display_name",
    "command_type",
    "parameters",
    "comment",
    "metadata",
    "output_type",
    "namespace",
    "parent_id",
    "children",
    "output",
    "status",
    "created_at",
    "updated_at",
    "status_updated_at",
    "error_class",
    "has_parent",
    "hidden",
    "requester",
    "is_event",
    "source_garden",
    "target_garden",
    "root_command_type",
]


@mcp.tool
def get_requests(
    include_children: bool = False,
    start: int = None,
    length: int = 10,
    order: Literal["asc", "desc"] = "asc",
    order_by: RequestFields = None,
    include_fields: list[RequestFields] = [
        "id",
        "command",
        "namespace",
        "system",
        "system_version",
        "instance_name",
        "status",
        "created_at",
        "comment",
        "source_garden",
        "metadata",
    ],
    garden_name: str = None,
    namespace: str = None,
    system_name: str = None,
    system_version: str = None,
    instance_name: str = None,
    command_name: str = None,
    comment: str = None,
):
    """
    Return a list of Request objects filtered by the provided parameters.

    Args:
        include_children (bool): Whether to include child requests. Defaults to False.
        start (int): The starting index of the requests to return. Defaults to None.
        length (int): The number of requests to return. Defaults to 10.
        order (Literal["asc", "desc"]): The order in which to return the requests. Defaults to "asc".
        order_by (RequestFields): The field to order the requests by. Defaults to None.
        include_fields (list[RequestFields]): The fields to include in the returned requests. Defaults to a list of common fields.
        garden_name (str): The name of the garden to filter by. Defaults to None.
        namespace (str): The namespace to filter by. Defaults to None.
        system_name (str): The name of the system to filter by. Defaults to None.
        system_version (str): The version of the system to filter by. Defaults to None.
        instance_name (str): The name of the instance to filter by. Defaults to None.
        command_name (str): The name of the command to filter by. Defaults to None.
        comment (str): The comment to filter by. Defaults to None.

    Returns:
        list: A list of Request objects filtered by the provided parameters.
    """

    client = EasyClient(**bg_connection_args)

    kwargs = {}
    query = []
    if include_children is not None:
        kwargs["include_children"] = include_children
    if start is not None:
        kwargs["start"] = start
    if length is not None:
        kwargs["length"] = length
    if order is not None:
        kwargs["order"] = order
    if order_by is not None:
        kwargs["order_by"] = order_by
    if include_fields is not None:
        kwargs["include_fields"] = include_fields

    if garden_name is not None:
        query.append(
            {"field_name": "garden_name", "modifier": "", "value": garden_name}
        )
    if namespace is not None:
        query.append({"field_name": "namespace", "modifier": "", "value": namespace})
    if system_name is not None:
        query.append(
            {"field_name": "system_name", "modifier": "", "value": system_name}
        )
    if system_version is not None:
        query.append(
            {"field_name": "system_version", "modifier": "", "value": system_version}
        )
    if instance_name is not None:
        query.append(
            {"field_name": "instance_name", "modifier": "", "value": instance_name}
        )
    if command_name is not None:
        query.append(
            {"field_name": "command_name", "modifier": "", "value": command_name}
        )
    if comment is not None:
        query.append({"field_name": "comment", "modifier": "", "value": comment})

    if len(query) > 0:
        kwargs["query"] = query

    requests = client.get_requests(**kwargs)
    return SchemaParser().serialize_request(
        request=requests, to_string=False, many=True
    )


@mcp.tool
def get_request(request_id: str):
    """Return a specific Request object for request_id"""
    client = EasyClient(**bg_connection_args)
    request = client.get_request(request_id)
    return SchemaParser().serialize_request(
        request=request, to_string=False, many=False
    )


@mcp.tool
def get_systems():
    """Returns the list of Systems connected"""
    client = EasyClient(**bg_connection_args)
    systems = client.find_systems()
    return SchemaParser().serialize_system(system=systems, to_string=False, many=True)


@mcp.tool
def get_gardens():
    """Returns the list of Gardens"""
    client = EasyClient(**bg_connection_args)
    gardens = client.get_gardens()
    return SchemaParser().serialize_garden(garden=gardens, to_string=False, many=True)


@mcp.tool
async def reload_white_list_tools():
    """Reload all of the system tools off the white list"""
    tools = await mcp.list_tools()
    for tool in tools:
        # Check custom metadata dictionary
        if tool.meta and tool.meta.get("generated") == True:
            mcp.remove_tool(tool.name)

    generate_commands()


# Create the ASGI application app for production servers
app = mcp.http_app(stateless_http=True)

if __name__ == "__main__":
    # Fallback for local python execution: transport="http" invokes Streamable HTTP
    # IMPORTANT: Must bind to 0.0.0.0 inside Docker
    uvicorn.run(
        "server:app",
        host=os.environ.get("MCP_BIND_HOST", "0.0.0.0"),
        port=int(os.environ.get("MCP_BIND_port", 8000)),
        log_level="info",
    )
