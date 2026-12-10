"""LangChain-native tools for the 5uai email assistant.

Every domain tool is a :class:`Tool`, a thin subclass of
``langchain_core.tools.StructuredTool`` that adds a ``namespace`` and a couple
of convenience helpers. The same object can therefore be:

* assigned directly to ``BaseAgent.tools`` and passed to LangGraph's
  ``create_agent`` / ``ToolNode``;
* invoked by an LLM using its generated Pydantic argument schema;
* dispatched by name through :class:`ToolRegistry`, which keeps the nice
  user-facing error messages used by the email router.

The public :func:`tool` decorator keeps the domain modules declarative. It
derives the argument model from the function signature (types, defaults and
parameter descriptions), so the schema exposed to the model and the runtime
validation are guaranteed to agree.
"""

from __future__ import annotations

import inspect
import re
import types
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Optional, Union, get_args, get_origin, get_type_hints

from langchain_core.tools import StructuredTool, ToolException
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model

JSONSchema = dict[str, Any]
ArgsModel = type[BaseModel]

_TOOL_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

_JSON_TYPE_NAMES = {
    "string": "a string",
    "integer": "an integer",
    "number": "a number",
    "boolean": "a boolean",
    "array": "an array",
    "object": "an object",
    "null": "null",
}

_JSON_TO_PYTHON = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
    "array": list,
    "object": dict,
}

_SIMPLE_TYPES = {
    str: "string",
    bool: "boolean",
    int: "integer",
    float: "number",
    list: "array",
    dict: "object",
}


class ToolError(ToolException):
    """An error that is safe to show to the user or the calling agent.

    It subclasses LangChain's ``ToolException`` so an agent with
    ``handle_tool_error=True`` receives the message instead of crashing.
    """


def _type_schema(annotation: Any) -> JSONSchema:
    """Translate a Python type annotation into (a subset of) JSON Schema."""
    if annotation is inspect.Parameter.empty or annotation is Any:
        return {}

    origin = get_origin(annotation)

    if origin in (Union, types.UnionType):
        arguments = get_args(annotation)
        options = [argument for argument in arguments if argument is not type(None)]
        if len(options) != 1:
            return {}
        schema = _type_schema(options[0])
        if len(options) != len(arguments) and isinstance(schema.get("type"), str):
            schema["type"] = [schema["type"], "null"]
        return schema

    if origin in (list, set, tuple):
        arguments = get_args(annotation)
        schema: JSONSchema = {"type": "array"}
        if arguments:
            schema["items"] = _type_schema(arguments[0])
        return schema

    if origin is dict:
        return {"type": "object"}

    if annotation in _SIMPLE_TYPES:
        return {"type": _SIMPLE_TYPES[annotation]}

    return {}


def _build_parameters(
    func: Callable[..., Any],
    descriptions: Mapping[str, str],
) -> JSONSchema:
    """Build the JSON Schema for a function's arguments."""
    signature = inspect.signature(func)
    try:
        type_hints = get_type_hints(func)
    except Exception:  # pragma: no cover - defensive for exotic annotations
        type_hints = {}

    properties: JSONSchema = {}
    required: list[str] = []

    for name, parameter in signature.parameters.items():
        if parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
            continue

        schema = _type_schema(type_hints.get(name, parameter.annotation))
        if name in descriptions:
            schema["description"] = descriptions[name]

        if parameter.default is parameter.empty:
            required.append(name)
        elif isinstance(parameter.default, (str, int, float, bool)):
            schema["default"] = parameter.default

        properties[name] = schema

    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def _python_type(schema: Mapping[str, Any]) -> Any:
    """Translate one of our JSON Schema type declarations back to Python."""
    declared = schema.get("type")
    names = [declared] if isinstance(declared, str) else list(declared or [])
    options = [_JSON_TO_PYTHON[name] for name in names if name in _JSON_TO_PYTHON]

    if not options:
        annotation: Any = Any
    elif len(options) == 1:
        annotation = options[0]
    else:
        annotation = Union[tuple(options)]

    if "null" in names:
        annotation = Optional[annotation]
    return annotation


def _build_args_model(tool_name: str, parameters: Mapping[str, Any]) -> ArgsModel:
    """Create the Pydantic model LangChain uses for validation and schemas."""
    required = set(parameters.get("required", ()))
    fields: dict[str, Any] = {}

    for parameter_name, specification in parameters.get("properties", {}).items():
        annotation = _python_type(specification)
        description = specification.get("description")
        if parameter_name in required:
            default: Any = ...
        else:
            default = specification.get("default")
        fields[parameter_name] = (
            annotation,
            Field(default, description=description),
        )

    model_name = "".join(char for char in tool_name.title() if char.isalnum())
    return create_model(
        f"{model_name}Args",
        __config__=ConfigDict(extra="forbid"),
        **fields,
    )


def _format_tool_error(error: Exception) -> str:
    """Turn a domain error into an LLM-readable tool message."""
    return f"{type(error).__name__}: {error}"


def _format_validation_error(error: ValidationError) -> str:
    """Turn a Pydantic validation error into a concise tool message."""
    details = []
    for detail in error.errors():
        location = ".".join(str(part) for part in detail.get("loc", ())) or "arguments"
        details.append(f"{location}: {detail.get('msg', 'invalid value')}")
    return "Invalid tool arguments: " + "; ".join(details)


class Tool(StructuredTool):
    """A LangChain ``StructuredTool`` tagged with an application namespace."""

    namespace: str

    @classmethod
    def from_callable(
        cls,
        func: Callable[..., Any],
        *,
        namespace: str,
        name: str | None = None,
        description: str | None = None,
        parameter_descriptions: Mapping[str, str] | None = None,
    ) -> "Tool":
        tool_name = name or func.__name__
        if not _TOOL_NAME_RE.fullmatch(tool_name):
            raise ValueError(f"Invalid tool name: {tool_name!r}")
        if not namespace:
            raise ValueError("A tool namespace is required.")

        descriptions = dict(parameter_descriptions or {})
        parameters = _build_parameters(func, descriptions)
        unknown = set(descriptions) - set(parameters["properties"])
        if unknown:
            raise ValueError(
                f"Descriptions given for unknown parameter(s) of {tool_name!r}: "
                f"{', '.join(sorted(unknown))}"
            )

        return cls.from_function(
            func=func,
            name=tool_name,
            description=description or inspect.getdoc(func) or tool_name,
            args_schema=_build_args_model(tool_name, parameters),
            infer_schema=False,
            handle_tool_error=_format_tool_error,
            handle_validation_error=_format_validation_error,
            namespace=namespace,
            metadata={"namespace": namespace},
        )

    @property
    def parameters(self) -> JSONSchema:
        """The JSON Schema of the tool arguments."""
        args_schema = self.args_schema
        if isinstance(args_schema, type) and issubclass(args_schema, BaseModel):
            return args_schema.model_json_schema()
        if isinstance(args_schema, dict):
            return args_schema
        return {}

    def to_schema(self) -> JSONSchema:
        """Return an OpenAI-compatible function-calling schema."""
        return convert_to_openai_tool(self)

    def as_langchain_tool(self) -> "Tool":
        """Return this tool as a LangChain tool (it already is one)."""
        return self

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        """Call the undecorated function directly.

        Prefer :meth:`invoke` when calling a tool as a LangChain/LLM tool.
        """
        if self.func is None:
            raise TypeError(f"Tool '{self.name}' has no synchronous implementation.")
        return self.func(*args, **kwargs)

    def __repr__(self) -> str:
        return f"<Tool {self.namespace}.{self.name}>"


def tool(
    *,
    namespace: str,
    name: str | None = None,
    description: str | None = None,
    parameter_descriptions: Mapping[str, str] | None = None,
) -> Callable[[Callable[..., Any]], Tool]:
    """Decorate a function and turn it into a LangChain-compatible :class:`Tool`."""

    def decorate(func: Callable[..., Any]) -> Tool:
        return Tool.from_callable(
            func,
            namespace=namespace,
            name=name,
            description=description,
            parameter_descriptions=parameter_descriptions,
        )

    return decorate


def _matches_type(value: Any, json_type: str) -> bool:
    if json_type == "string":
        return isinstance(value, str)
    if json_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if json_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if json_type == "boolean":
        return isinstance(value, bool)
    if json_type == "array":
        return isinstance(value, (list, tuple))
    if json_type == "object":
        return isinstance(value, Mapping)
    if json_type == "null":
        return value is None
    return True


def _validate_value(path: str, value: Any, schema: Mapping[str, Any]) -> None:
    # Pydantic represents optional fields as {"anyOf": [...]}, in which case we
    # leave the final check to Pydantic. Plain fields carry a "type".
    declared = schema.get("type")
    if declared:
        expected = [declared] if isinstance(declared, str) else list(declared)
        if not any(_matches_type(value, json_type) for json_type in expected):
            readable = " or ".join(
                _JSON_TYPE_NAMES.get(json_type, json_type) for json_type in expected
            )
            raise ToolError(f"Argument '{path}' must be {readable}.")

    item_schema = schema.get("items")
    if isinstance(value, (list, tuple)) and isinstance(item_schema, dict):
        for index, item in enumerate(value):
            _validate_value(f"{path}[{index}]", item, item_schema)


def _validate_arguments(tool: Tool, arguments: Mapping[str, Any]) -> None:
    parameters = tool.parameters
    properties = parameters.get("properties", {})

    unknown = sorted(str(key) for key in set(arguments) - set(properties))
    if unknown:
        accepted = ", ".join(sorted(properties)) or "none"
        raise ToolError(
            f"Unknown argument(s) for '{tool.name}': {', '.join(unknown)}. "
            f"Accepted arguments: {accepted}."
        )

    missing = [
        name for name in parameters.get("required", ()) if name not in arguments
    ]
    if missing:
        raise ToolError(
            f"Missing required argument(s) for '{tool.name}': {', '.join(missing)}."
        )

    for name, value in arguments.items():
        _validate_value(str(name), value, properties[name])


class ToolRegistry:
    """A collection of tools that can be listed and invoked by name."""

    def __init__(self, tools: Iterable[Tool] = ()) -> None:
        self._tools: dict[str, Tool] = {}
        for current in tools:
            self.register(current)

    def register(self, tool: Tool) -> None:
        if not isinstance(tool, Tool):
            raise TypeError("Only Tool instances can be registered.")
        if tool.name in self._tools:
            raise ValueError(f"Duplicate tool name: {tool.name!r}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool:
        try:
            return self._tools[name]
        except KeyError:
            available = ", ".join(self.names()) or "none"
            raise ToolError(
                f"Unknown tool '{name}'. Available tools: {available}."
            ) from None

    def invoke(
        self, name: str, arguments: Mapping[str, Any] | None = None
    ) -> Any:
        """Validate ``arguments`` and call the named tool."""
        tool = self.get(name)

        if arguments is None:
            arguments = {}
        elif not isinstance(arguments, Mapping):
            raise ToolError(f"Arguments for '{name}' must be an object.")

        normalized = dict(arguments)
        _validate_arguments(tool, normalized)

        # Call the function directly so the registry keeps raising ToolError
        # for the router. LangChain's ``invoke`` path (used by agents) handles
        # ToolError/validation errors and returns their message to the model.
        try:
            return tool(**normalized)
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError(f"Tool '{name}' failed: {exc}") from exc

    def tools(self, namespace: str | None = None) -> list[Tool]:
        selected = [
            tool
            for tool in self._tools.values()
            if namespace is None or tool.namespace == namespace
        ]
        return sorted(selected, key=lambda tool: (tool.namespace, tool.name))

    def names(self) -> list[str]:
        return sorted(self._tools)

    def schemas(self, namespace: str | None = None) -> list[JSONSchema]:
        return [tool.to_schema() for tool in self.tools(namespace)]

    def __len__(self) -> int:
        return len(self._tools)

    def __iter__(self):
        return iter(self.tools())

    def __contains__(self, name: object) -> bool:
        return name in self._tools
