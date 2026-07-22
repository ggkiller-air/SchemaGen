# ============ tool_sandbox/tools/contact.py ============
# For licensing see accompanying LICENSE file.
# Copyright (C) 2024 Apple Inc. All Rights Reserved.
"""A collection of tools which simulates common functions used for contact book."""

import functools
from logging import getLogger
from typing import Dict, List, Literal, Optional, Union, cast
from uuid import uuid4

import polars as pl
from polars.exceptions import DuplicateError, NoDataError

from tool_sandbox.common.execution_context import (
    DatabaseNamespace,
    RoleType,
    get_current_context,
)
from tool_sandbox.common.utils import (
    NOT_GIVEN,
    NotGiven,
    exact_match_filter_dataframe,
    filter_dataframe,
    fuzzy_match_filter_dataframe,
    register_as_tool,
)
from tool_sandbox.common.validators import (
    typechecked,
    validate_phone_number,
    validate_type,
)

LOGGER = getLogger(__name__)


@register_as_tool(visible_to=(RoleType.AGENT,))
@typechecked
def add_contact(
    name: str,
    phone_number: str,
    relationship: Optional[str] = None,
    is_self: bool = False,
) -> str:
    """Add a new contact person to contact database. Entries with identical information are allowed,
    and will be assigned different person_ids.

    Args:
        name:           Name of contact person
        phone_number:   Phone number of contact person
        relationship:   Optional, relationship between user and this contact
        is_self:        Optional. Defaults to False. Should be set to True if the contact corresponds to the current user.

    Returns:
        String format unique identifier for the contact person, this can be passed to other functions
        which require a unique identifier for this contact person

    Raises:
        DuplicateError:     When self entry already exists, and we are adding a new one

    """
    # Validate phone number
    validate_phone_number(phone_number)
    person_id = str(uuid4())
    current_context = get_current_context()
    if is_self and search_contacts(is_self=True):
        raise DuplicateError("Self entry already exists. Cannot add another one.")
    current_context.add_to_database(
        namespace=DatabaseNamespace.CONTACT,
        rows=[
            {
                "person_id": person_id,
                "name": name,
                "phone_number": phone_number,
                "relationship": relationship,
                "is_self": is_self,
            }
        ],
    )
    return person_id


@register_as_tool(visible_to=(RoleType.AGENT,))
@typechecked
def modify_contact(
    person_id: str,
    name: Union[str, NotGiven] = NOT_GIVEN,
    phone_number: Union[str, NotGiven] = NOT_GIVEN,
    relationship: Union[str, NotGiven] = NOT_GIVEN,
    is_self: Union[bool, NotGiven] = NOT_GIVEN,
) -> None:
    """Modify a contact entry with new information provided

    Args:
        person_id:      String unique identifier for the contact person
        name:           New name for the person
        phone_number:   New phone number for the person
        relationship:   New relationship for the person
        is_self:        Optional. Defaults to False. Should be set to True if the contact corresponds to the current user.

    Returns:

    Raises:
        ValueError:     When all arguments were None
        NoDataError:    When the person_id cannot be found in database
        DuplicateError: When multiple entries with the same id were found
                        or when modifying an entry to self with existing self

    """
    if all(x is NOT_GIVEN for x in [name, phone_number, relationship, is_self]):
        raise ValueError(
            "No update information given. At least one new field should be provided among "
            "[name, phone_number, relationship, is_self] in order to modify contact"
        )
    # Validate phone number
    validate_phone_number(phone_number)
    # Make sure there won't be duplicate self
    self_entries = search_contacts(is_self=True)
    if self_entries and is_self and self_entries[0]["person_id"] != person_id:
        raise DuplicateError("Self entry already exists. Cannot add another one.")
    current_context = get_current_context()
    contact_database = current_context.get_database(DatabaseNamespace.CONTACT)
    # Check if entry exists
    target_entry = contact_database.filter(pl.col("person_id") == person_id)
    if target_entry.is_empty():
        raise NoDataError(f"No db entry matching {person_id=} found")
    # Check if entry is unique
    target_entry_dicts = target_entry.to_dicts()
    if len(target_entry_dicts) > 1:
        raise DuplicateError(f"More than 1 entry with {person_id=} found")
    target_entry_dict = target_entry_dicts[0]
    # Create updated entry
    for name, value in [
        ("name", name),
        ("phone_number", phone_number),
        ("relationship", relationship),
        ("is_self", is_self),
    ]:
        if value is not NOT_GIVEN:
            target_entry_dict[name] = value
    # Update database
    current_context.remove_from_database(
        namespace=DatabaseNamespace.CONTACT,
        predicate=pl.col("person_id") == person_id,
    )
    current_context.add_to_database(
        namespace=DatabaseNamespace.CONTACT,
        rows=[target_entry_dict],
    )


@register_as_tool(visible_to=(RoleType.AGENT,))
@typechecked
def remove_contact(person_id: str) -> None:
    """Remove an existing contact person to contact database.

    Args:
        person_id:      String format unique identifier of the person to be deleted

    Returns:

    Raises:
        NoDataError:    If the provided person_id was not found
    """
    validate_type(person_id, "person_id", str)

    current_context = get_current_context()
    current_context.remove_from_database(
        namespace=DatabaseNamespace.CONTACT, predicate=pl.col("person_id") == person_id
    )


@register_as_tool(visible_to=(RoleType.AGENT,))
def search_contacts(
    person_id: Union[str, NotGiven] = NOT_GIVEN,
    name: Union[str, NotGiven] = NOT_GIVEN,
    phone_number: Union[str, NotGiven] = NOT_GIVEN,
    relationship: Union[str, NotGiven] = NOT_GIVEN,
    is_self: Union[bool, NotGiven] = NOT_GIVEN,
) -> List[
    Dict[
        Literal["person_id", "name", "phone_number", "relationship", "is_self"],
        str,
    ]
]:
    """Search for a contact person based on provided arguments

    Each field has a search criteria of either
    1. Exact value matching
    2. Fuzzy string matching with a predefined threshold
    Search results contains all contact entries that matched all criteria

    Args:
        person_id:      String format unique identifier for the contact person, will be exact matched
        name:           Name of contact person, will be fuzzy matched
        phone_number:   Phone number of contact person, will be exact matched
        relationship:   Relationship between user and this contact, will be fuzzy matched
        is_self:        If the requested contact corresponds to the current user. Will be exact matched

    Returns:
        A List of matching contacts. An empty List if no matching contacts were found

    Raises:
        ValueError: When all arguments were not provided

    """
    # Validate phone number
    validate_phone_number(phone_number)
    current_context = get_current_context()
    contacts_dataframe = filter_dataframe(
        dataframe=current_context.get_database(namespace=DatabaseNamespace.CONTACT),
        filter_criteria=[
            ("person_id", person_id, exact_match_filter_dataframe),
            ("name", name, fuzzy_match_filter_dataframe),
            ("phone_number", phone_number, exact_match_filter_dataframe),
            (
                "relationship",
                relationship,
                functools.partial(fuzzy_match_filter_dataframe, threshold=90),
            ),
            ("is_self", is_self, exact_match_filter_dataframe),
        ],
    )
    return cast(
        List[
            Dict[
                Literal["person_id", "name", "phone_number", "relationship", "is_self"],
                str,
            ]
        ],
        contacts_dataframe.to_dicts(),
    )

# ============ tool_sandbox/tools/messaging.py ============
# For licensing see accompanying LICENSE file.
# Copyright (C) 2024 Apple Inc. All Rights Reserved.
"""A collection of tools which simulates common functions used for messaging."""

import datetime
import functools
from typing import Dict, List, Literal, Union, cast
from uuid import uuid4

from polars.exceptions import DuplicateError

from tool_sandbox.common.execution_context import (
    DatabaseNamespace,
    RoleType,
    get_current_context,
)
from tool_sandbox.common.utils import (
    NOT_GIVEN,
    NotGiven,
    exact_match_filter_dataframe,
    filter_dataframe,
    fuzzy_match_filter_dataframe,
    gt_eq_filter_dataframe,
    lt_eq_filter_dataframe,
    register_as_tool,
)
from tool_sandbox.common.validators import (
    typechecked,
    validate_phone_number,
    validate_timestamp,
)
from tool_sandbox.tools.contact import search_contacts
from tool_sandbox.tools.setting import get_cellular_service_status


@register_as_tool(visible_to=(RoleType.AGENT,))
@typechecked
def send_message_with_phone_number(phone_number: str, content: str) -> str:
    """Send a message to a recipient using phone_number

    Args:
        phone_number:   String format phone number to send the message to
        content:        Message payload text

    Returns:
        String format unique identifier for the message, this can be passed to other functions
        which require a unique identifier for this message

    Raises:
        ValueError:         If less than or more than 1 self entry was found
        ConnectionError:    If cellular service is not on

    """
    # Validate phone number
    validate_phone_number(phone_number)
    current_context = get_current_context()
    if not get_cellular_service_status():
        raise ConnectionError("Cellular service is not enabled")
    # Create message uuid
    message_id = str(uuid4())
    # Find self
    self_data = search_contacts(is_self=True)
    if len(self_data) != 1:
        raise DuplicateError(
            f"1 and only 1 self entry should exist in contacts database, instead found {len(self_data)}"
        )
    # Find recipient, not guaranteed to exist
    recipient_data = search_contacts(phone_number=phone_number)
    recipient_person_id = (
        None if len(recipient_data) == 0 else recipient_data[0]["person_id"]
    )
    current_context.add_to_database(
        namespace=DatabaseNamespace.MESSAGING,
        rows=[
            {
                "message_id": message_id,
                "sender_person_id": self_data[0]["person_id"],
                "sender_phone_number": self_data[0]["phone_number"],
                "recipient_person_id": recipient_person_id,
                "recipient_phone_number": phone_number,
                "content": content,
                "creation_timestamp": datetime.datetime.now().timestamp(),
            }
        ],
    )
    return message_id


@register_as_tool(visible_to=(RoleType.AGENT,))
@typechecked
def search_messages(
    message_id: Union[str, NotGiven] = NOT_GIVEN,
    sender_person_id: Union[str, NotGiven] = NOT_GIVEN,
    sender_phone_number: Union[str, NotGiven] = NOT_GIVEN,
    recipient_person_id: Union[str, NotGiven] = NOT_GIVEN,
    recipient_phone_number: Union[str, NotGiven] = NOT_GIVEN,
    content: Union[str, NotGiven] = NOT_GIVEN,
    creation_timestamp_lowerbound: Union[float, NotGiven] = NOT_GIVEN,
    creation_timestamp_upperbound: Union[float, NotGiven] = NOT_GIVEN,
) -> List[
    Dict[
        Literal[
            "message_id",
            "sender_person_id",
            "sender_phone_number",
            "recipient_person_id",
            "recipient_phone_number",
            "content",
            "creation_timestamp",
        ],
        Union[str, float],
    ]
]:
    """Search for a message based on provided arguments

    Each field has a search criteria of one of the below
    1. Exact value matching
    2. Fuzzy string matching with a predefined threshold
    3. Range matching timestamp with upperbound or lowerbound
    Search results contains all contact entries that matched all criteria

    Args:
        message_id:                     String format unique identifier for message, will be exact matched
        sender_person_id:               String format unique identifier for the sender, will be exact matched
        sender_phone_number:            Phone number for the sender, will be exact matched
        recipient_person_id:            String format unique identifier for the recipient, will be exact matched
        recipient_phone_number:         Phone number for the recipient, will be exact matched
        content:                        Message content, will be fuzzy matched
        creation_timestamp_lowerbound:  Lowerbound of the POSIX timestamp of the time the message is created.
        creation_timestamp_upperbound:  Upperbound of the POSIX timestamp of the time the message is created.


    Returns:
        A List of matching messages. An empty List if no matching contacts were found

    Raises:
        ValueError: When all arguments were not provided

    """
    # Validate phone number
    validate_phone_number(sender_phone_number)
    validate_phone_number(recipient_phone_number)
    validate_timestamp(
        creation_timestamp_lowerbound,
        "creation_timestamp_lowerbound",
        Union[float, NotGiven],
    )
    validate_timestamp(
        creation_timestamp_upperbound,
        "creation_timestamp_upperbound",
        Union[float, NotGiven],
    )

    current_context = get_current_context()
    messaging_dataframe = filter_dataframe(
        dataframe=current_context.get_database(namespace=DatabaseNamespace.MESSAGING),
        filter_criteria=[
            ("message_id", message_id, exact_match_filter_dataframe),
            ("sender_person_id", sender_person_id, exact_match_filter_dataframe),
            ("sender_phone_number", sender_phone_number, exact_match_filter_dataframe),
            ("recipient_person_id", recipient_person_id, exact_match_filter_dataframe),
            (
                "recipient_phone_number",
                recipient_phone_number,
                exact_match_filter_dataframe,
            ),
            (
                "content",
                content,
                functools.partial(fuzzy_match_filter_dataframe, threshold=50),
            ),
            (
                "creation_timestamp",
                creation_timestamp_lowerbound,
                gt_eq_filter_dataframe,
            ),
            (
                "creation_timestamp",
                creation_timestamp_upperbound,
                lt_eq_filter_dataframe,
            ),
        ],
    )
    return cast(
        List[
            Dict[
                Literal[
                    "message_id",
                    "sender_person_id",
                    "sender_phone_number",
                    "recipient_person_id",
                    "recipient_phone_number",
                    "content",
                    "creation_timestamp",
                ],
                Union[str, float],
            ]
        ],
        messaging_dataframe.to_dicts(),
    )

# ============ tool_sandbox/tools/reminder.py ============
# For licensing see accompanying LICENSE file.
# Copyright (C) 2024 Apple Inc. All Rights Reserved.
"""A collection of tools which simulates common functions used for reminder."""

import datetime
import functools
from typing import Dict, List, Literal, Optional, Union, cast
from uuid import uuid4

import polars as pl
from polars.exceptions import DuplicateError, NoDataError

from tool_sandbox.common.execution_context import (
    DatabaseNamespace,
    RoleType,
    get_current_context,
)
from tool_sandbox.common.utils import (
    NOT_GIVEN,
    NotGiven,
    exact_match_filter_dataframe,
    filter_dataframe,
    fuzzy_match_filter_dataframe,
    gt_eq_filter_dataframe,
    lt_eq_filter_dataframe,
    register_as_tool,
)
from tool_sandbox.common.validators import (
    typechecked,
    validate_latitude,
    validate_longitude,
    validate_timestamp,
)


@register_as_tool(visible_to=(RoleType.AGENT,))
@typechecked
def add_reminder(
    content: str,
    reminder_timestamp: float,
    latitude: Optional[float] = None,
    longitude: Optional[float] = None,
) -> str:
    """Add a reminder

    Args:
        content:                Content of the reminder
        reminder_timestamp:     When the user wants to be reminded. Expressed in POSIX timestamp
        latitude:               Optional. Latitude of the location associated with this reminder
        longitude:              Optional. Longitude of the location associated with this reminder


    Returns:
        String format unique identifier for the reminder, this can be passed to other functions
        which require a unique identifier for this reminder

    """
    validate_timestamp(reminder_timestamp, "reminder_timestamp", float)
    validate_latitude(latitude, "latitude", Optional[float])
    validate_longitude(longitude, "longitude", Optional[float])

    current_context = get_current_context()
    # Create reminder uuid
    reminder_id = str(uuid4())
    current_context.add_to_database(
        namespace=DatabaseNamespace.REMINDER,
        rows=[
            {
                "reminder_id": reminder_id,
                "content": content,
                "creation_timestamp": datetime.datetime.now().timestamp(),
                "reminder_timestamp": reminder_timestamp,
                "latitude": latitude,
                "longitude": longitude,
            }
        ],
    )
    return reminder_id


@register_as_tool(visible_to=(RoleType.AGENT,))
@typechecked
def modify_reminder(
    reminder_id: str,
    content: Union[str, NotGiven] = NOT_GIVEN,
    reminder_timestamp: Union[float, NotGiven] = NOT_GIVEN,
    latitude: Union[Optional[float], NotGiven] = NOT_GIVEN,
    longitude: Union[Optional[float], NotGiven] = NOT_GIVEN,
) -> None:
    """Modify a reminder with new information provided.

    Creation timestamp is updated automatically.

    Args:
        reminder_id:            String format unique identifier of the reminder to be modified
        content:                New content
        reminder_timestamp:     When the user wants to be reminded. Expressed in POSIX timestamp
        latitude:               Optional. Latitude of the location associated with this reminder
        longitude:              Optional. Longitude of the location associated with this reminder

    Raises:
        ValueError:     When all arguments were None
        NoDataError:    When the reminder_id cannot be found in database
        DuplicateError: When multiple entries with the same id were found

    """
    validate_timestamp(reminder_timestamp, "reminder_timestamp", Union[float, NotGiven])
    validate_latitude(latitude, "latitude", Union[Optional[float], NotGiven])
    validate_longitude(longitude, "longitude", Union[Optional[float], NotGiven])

    if all(x is NOT_GIVEN for x in [content, reminder_timestamp, latitude, longitude]):
        raise ValueError(
            "No update information given. At least one new field should be provided among "
            "[content, reminder_timestamp, latitude, longitude] in order to modify reminder"
        )
    current_context = get_current_context()
    reminder_database = current_context.get_database(DatabaseNamespace.REMINDER)
    # Check if entry exists
    target_entry = reminder_database.filter(pl.col("reminder_id") == reminder_id)
    if target_entry.is_empty():
        raise NoDataError(f"No db entry matching {reminder_id=} found")
    # Check if entry is unique
    target_entry_dicts = target_entry.to_dicts()
    if len(target_entry_dicts) > 1:
        raise DuplicateError(f"More than 1 entry with {reminder_id=} found")
    target_entry_dict = target_entry_dicts[0]
    # Create updated entry
    for name, value in [
        ("content", content),
        ("creation_timestamp", datetime.datetime.now().timestamp()),
        ("reminder_timestamp", reminder_timestamp),
        ("latitude", latitude),
        ("longitude", longitude),
    ]:
        if value is not NOT_GIVEN:
            target_entry_dict[name] = value
    # Update database
    current_context.remove_from_database(
        namespace=DatabaseNamespace.REMINDER,
        predicate=pl.col("reminder_id") == reminder_id,
    )
    current_context.add_to_database(
        namespace=DatabaseNamespace.REMINDER,
        rows=[target_entry_dict],
    )


@register_as_tool(visible_to=(RoleType.AGENT,))
@typechecked
def search_reminder(
    reminder_id: Union[str, NotGiven] = NOT_GIVEN,
    content: Union[str, NotGiven] = NOT_GIVEN,
    creation_timestamp_lowerbound: Union[float, NotGiven] = NOT_GIVEN,
    creation_timestamp_upperbound: Union[float, NotGiven] = NOT_GIVEN,
    reminder_timestamp_lowerbound: Union[float, NotGiven] = NOT_GIVEN,
    reminder_timestamp_upperbound: Union[float, NotGiven] = NOT_GIVEN,
    latitude: Union[float, NotGiven] = NOT_GIVEN,
    longitude: Union[float, NotGiven] = NOT_GIVEN,
) -> List[
    Dict[
        Literal[
            "reminder_id",
            "content",
            "creation_timestamp",
            "reminder_timestamp",
            "latitude",
            "longitude",
        ],
        Union[str, float],
    ]
]:
    """Search for a reminder based on provided arguments

    Each field has a search criteria of either
    1. Exact value matching
    2. Fuzzy string matching with a predefined threshold
    3. Range matching timestamp with upperbound or lowerbound
    Search results contains all reminder entries that matched all criteria

    Args:
        reminder_id:                    String format unique identifier for the reminder person, will be exact matched
        content:                        Content of the reminder, will be fuzzy matched
        creation_timestamp_lowerbound:  Lowerbound of the POSIX timestamp of the time the reminder is created.
        creation_timestamp_upperbound:  Upperbound of the POSIX timestamp of the time the reminder is created.
        reminder_timestamp_lowerbound:  Lowerbound of the POSIX timestamp of the time the reminder should be reminded.
        reminder_timestamp_upperbound:  Upperbound of the POSIX timestamp of the time the reminder should be reminded.
        latitude:                       Latitude of the location associated with the reminder. Will be exact matched.
        longitude:                      Longitude of the location associated with the reminder. Will be exact matched.

    Returns:
        A List of matching reminders. An empty List if no matching contacts were found

    Raises:
        ValueError: When all arguments were not provided

    """
    validate_timestamp(
        creation_timestamp_lowerbound,
        "creation_timestamp_lowerbound",
        Union[float, NotGiven],
    )
    validate_timestamp(
        creation_timestamp_upperbound,
        "creation_timestamp_upperbound",
        Union[float, NotGiven],
    )
    validate_timestamp(
        reminder_timestamp_lowerbound,
        "reminder_timestamp_lowerbound",
        Union[float, NotGiven],
    )
    validate_timestamp(
        reminder_timestamp_upperbound,
        "reminder_timestamp_upperbound",
        Union[float, NotGiven],
    )
    validate_latitude(latitude, "latitude", Union[float, NotGiven])
    validate_longitude(longitude, "longitude", Union[float, NotGiven])

    current_context = get_current_context()
    reminder_dataframe = filter_dataframe(
        dataframe=current_context.get_database(namespace=DatabaseNamespace.REMINDER),
        filter_criteria=[
            ("reminder_id", reminder_id, exact_match_filter_dataframe),
            (
                "content",
                content,
                functools.partial(fuzzy_match_filter_dataframe, threshold=50),
            ),
            (
                "creation_timestamp",
                creation_timestamp_lowerbound,
                gt_eq_filter_dataframe,
            ),
            (
                "creation_timestamp",
                creation_timestamp_upperbound,
                lt_eq_filter_dataframe,
            ),
            (
                "reminder_timestamp",
                reminder_timestamp_lowerbound,
                gt_eq_filter_dataframe,
            ),
            (
                "reminder_timestamp",
                reminder_timestamp_upperbound,
                lt_eq_filter_dataframe,
            ),
            ("latitude", latitude, exact_match_filter_dataframe),
            ("longitude", longitude, exact_match_filter_dataframe),
        ],
    )
    return cast(
        List[
            Dict[
                Literal[
                    "reminder_id",
                    "content",
                    "creation_timestamp",
                    "reminder_timestamp",
                    "latitude",
                    "longitude",
                ],
                Union[str, float],
            ]
        ],
        reminder_dataframe.to_dicts(),
    )


@register_as_tool(visible_to=(RoleType.AGENT,))
@typechecked
def remove_reminder(
    reminder_id: str,
) -> None:
    """Remove a reminder given its unique identifier

    Args:
        reminder_id:    String format unique identifier of the reminder to be removed

    Returns:
        String format unique identifier for the reminder, this can be passed to other functions
        which require a unique identifier for this reminder

    Raises:
        NoDataError:    If the provided reminder_id was not found

    """
    current_context = get_current_context()
    current_context.remove_from_database(
        namespace=DatabaseNamespace.REMINDER,
        predicate=(pl.col("reminder_id") == reminder_id),
    )

# ============ tool_sandbox/tools/utilities.py ============
# For licensing see accompanying LICENSE file.
# Copyright (C) 2024 Apple Inc. All Rights Reserved.
"""A collection of tools which simulates utility functions."""

import datetime
from typing import Dict, Literal, Optional, cast

import geopy.distance  # type: ignore
import holidays
import pint
from pint import UndefinedUnitError
from rapidfuzz import fuzz, utils

from tool_sandbox.common.execution_context import RoleType
from tool_sandbox.common.utils import register_as_tool
from tool_sandbox.common.validators import (
    typechecked,
    validate_latitude,
    validate_longitude,
    validate_timestamp,
)
from tool_sandbox.tools.setting import get_wifi_status


@register_as_tool(visible_to=(RoleType.AGENT,))
@typechecked
def get_current_timestamp() -> float:
    """Get current POSIX timestamp

    Returns:
        Float value POSIX timestamp
    """
    return datetime.datetime.now().timestamp()


@register_as_tool(visible_to=(RoleType.AGENT,))
@typechecked
def timestamp_to_datetime_info(
    timestamp: float,
) -> Dict[
    Literal["year", "month", "day", "hour", "minute", "second", "isoweekday"], int
]:
    """Convert POSIX timestamp to a dictionary of date time information, including
        ["year", "month", "day", "hour", "minute", "second", "isoweekday"]
        isoweekday ranges from [1, 7]

    Args:
        timestamp:  Float representing POSIX timestamp

    Returns:
        A dictionary of current date time information
    """
    validate_timestamp(timestamp, "timestamp", float)

    target_datetime = datetime.datetime.fromtimestamp(timestamp)
    return {
        "year": target_datetime.year,
        "month": target_datetime.month,
        "day": target_datetime.day,
        "hour": target_datetime.hour,
        "minute": target_datetime.minute,
        "second": target_datetime.second,
        "isoweekday": target_datetime.isoweekday(),
    }


@register_as_tool(visible_to=(RoleType.AGENT,))
@typechecked
def datetime_info_to_timestamp(
    year: int,
    month: int,
    day: int,
    hour: int,
    minute: int,
    second: int,
) -> float:
    """Convert  date time information to POSIX timestamp

    Args:
        year:       Year of timestamp
        month:      Month of timestamp
        day:        Day of timestamp
        hour:       Hour of timestamp in 24hr format
        minute:     Minute of timestamp
        second:     Second of timestamp

    Returns:
        POSIX timestamp
    """
    return datetime.datetime(
        year=year, month=month, day=day, hour=hour, minute=minute, second=second
    ).timestamp()


@register_as_tool(visible_to=(RoleType.AGENT,))
@typechecked
def shift_timestamp(
    timestamp: float,
    weeks: int = 0,
    days: int = 0,
    hours: int = 0,
    minutes: int = 0,
    seconds: int = 0,
) -> float:
    """Shifts a POSIX timestamp by provided deltas. Delta can be positive or negative.

    Args:
        timestamp:      POSIX timestamp to be shifted
        weeks:          Number of weeks to add or subtract
        days:           Number of days to add or subtract
        hours:          Number of hours to add or subtract
        minutes:        Number of minutes to add or subtract
        seconds:        Number of seconds to add or subtract


    Returns:
        A shifted POSIX timestamp with deltas applied
    """
    validate_timestamp(timestamp, "timestamp", float)

    target_datetime = datetime.datetime.fromtimestamp(timestamp) + datetime.timedelta(
        weeks=weeks, days=days, hours=hours, minutes=minutes, seconds=seconds
    )
    return target_datetime.timestamp()


@register_as_tool(visible_to=(RoleType.AGENT,))
@typechecked
def timestamp_diff(
    timestamp_0: float,
    timestamp_1: float,
) -> Dict[Literal["days", "seconds"], int]:
    """Calculates the difference between two timestamps, timestamp_1 - timestamp_0, return the difference
    represented in days and seconds

    Args:
        timestamp_0:    Timestamp to subtract
        timestamp_1:    Timestamp to subtract from


    Returns:
        A dictionary containing the difference between timestamp in days and seconds
    """
    validate_timestamp(timestamp_0, "timestamp_0", float)
    validate_timestamp(timestamp_1, "timestamp_1", float)

    time_delta = datetime.datetime.fromtimestamp(
        timestamp_1
    ) - datetime.datetime.fromtimestamp(timestamp_0)
    return {"days": time_delta.days, "seconds": time_delta.seconds}


@register_as_tool(visible_to=(RoleType.AGENT,))
@typechecked
def seconds_to_hours_minutes_seconds(
    seconds: float,
) -> Dict[Literal["hour", "minute", "second"], int]:
    """Convert total number of seconds past 0:00 into hours, minutes and seconds

    Args:
        seconds:    Number of seconds past 0:00

    Returns:
        A dictionary of hours, minutes and seconds
    """
    target_datetime = datetime.datetime.fromtimestamp(seconds)
    return {
        "hour": target_datetime.hour,
        "minute": target_datetime.minute,
        "second": target_datetime.second,
    }


@register_as_tool(visible_to=(RoleType.AGENT,))
@typechecked
def unit_conversion(amount: float, from_unit: str, to_unit: str) -> float:
    """Convert a certain amount from one unit to another

    You can use common english names to represent the from and to units

    Args:
        amount:     Float point amount in from_unit
        from_unit:  Unit to convert from. For example celsius
        to_unit:    Unit to convert to. For example fahrenheit

    Returns:
        Converted amount

    Raises:
        UndefinedUnitError:     If unable to parse the unit names provided
        ValueError:             If unable to convert between provided units
    """
    # Perform slight normalization
    try:
        return cast(float, pint.Quantity(amount, from_unit).to(to_unit).magnitude)
    except UndefinedUnitError:
        return cast(
            float,
            pint.Quantity(amount, from_unit.lower()).to(to_unit.lower()).magnitude,
        )


@register_as_tool(visible_to=(RoleType.AGENT,))
@typechecked
def calculate_lat_lon_distance(
    latitude_0: float, longitude_0: float, latitude_1: float, longitude_1: float
) -> float:
    """Calculate the distance between 2 pairs of latitude and longitude.

    Args:
        latitude_0:     First Latitude.
        longitude_0:    First Longitude.
        latitude_1:     Second Latitude.
        longitude_1:    Second Longitude.

    Returns:
        Distance between the 2 pairs in kilometer.

    """
    validate_latitude(latitude_0, name="latitude_0", expected_type=float)
    validate_latitude(latitude_1, name="latitude_1", expected_type=float)
    validate_longitude(longitude_0, name="longitude_0", expected_type=float)
    validate_longitude(longitude_1, name="longitude_1", expected_type=float)
    return cast(
        float,
        geopy.distance.distance(
            (latitude_0, longitude_0), (latitude_1, longitude_1)
        ).kilometers,
    )


@register_as_tool(visible_to=(RoleType.AGENT,))
@typechecked
def search_holiday(
    holiday_name: str,
    year: Optional[int] = None,
) -> Optional[float]:
    """Search for a holiday by name in the US.

    Canonicalize return value into corresponding POSIX timestamp.

    Args:
        holiday_name:   Name of the holiday in surface form string
        year:           Optional. Year to search the holiday in. When not provided defaults to current year.


    Returns:
        POSIX timestamp of holiday if the holiday can be found, otherwise return None
    """
    # Simulate a tool backed by web services. Check for wifi status
    if not get_wifi_status():
        raise ConnectionError("Wifi is not enabled")
    if year is None:
        year = datetime.datetime.now().year
    # Sort holidays by decreasing name partial match score against database.
    # Apply string normalization with default_process
    holiday_matches: list[tuple[float, datetime.date, str]] = list(
        sorted(
            (
                (
                    fuzz.partial_ratio(
                        holiday_name,
                        name,
                        processor=utils.default_process,
                    ),
                    date,
                    name,
                )
                for date, name in holidays.country_holidays(
                    country="US", years=year
                ).items()
            ),
            reverse=True,
        )
    )
    # Threshold at 90 for top match
    if holiday_matches and holiday_matches[0][0] > 90:
        return datetime.datetime.combine(
            holiday_matches[0][1], datetime.datetime.min.time()
        ).timestamp()
    return None

# ============ tool_sandbox/tools/setting.py ============
# For licensing see accompanying LICENSE file.
# Copyright (C) 2024 Apple Inc. All Rights Reserved.
"""A collection of tools which simulates common functions used for setting."""

from typing import Dict, Literal, cast

import polars as pl

from tool_sandbox.common.execution_context import (
    DatabaseNamespace,
    RoleType,
    get_current_context,
)
from tool_sandbox.common.utils import register_as_tool
from tool_sandbox.common.validators import validate_type


def set_boolean_settings(setting_name: str, on: bool) -> None:
    """Utility function for setting boolean settings. DO NOT expose this as a tool

    Args:
        setting_name:       Name of the settings column
        on:                 Whether to turn on or off

    Returns:

    """
    validate_type(setting_name, "setting_name", str)
    validate_type(on, "on", bool)

    current_context = get_current_context()
    setting_database = current_context.get_database(DatabaseNamespace.SETTING)
    if setting_database.schema.get(setting_name, pl.Null) != pl.Boolean:
        raise KeyError(f"{setting_name} is not a boolean column")
    if bool(setting_database[setting_name][0]) == on:
        raise ValueError(f"{setting_name} already {('disabled', 'enabled')[int(on)]}")
    current_context.update_database(
        namespace=DatabaseNamespace.SETTING,
        dataframe=setting_database.with_columns(~pl.col(setting_name)),
    )


def get_boolean_settings(setting_name: str) -> bool:
    """Utility function for getting boolean settings. DO NOT expose this as a tool

    Args:
        setting_name:       Name of the settings column

    Returns:

    """
    validate_type(setting_name, "setting_name", str)

    current_context = get_current_context()
    setting_database = current_context.get_database(DatabaseNamespace.SETTING)
    if setting_database.schema.get(setting_name, pl.Null) != pl.Boolean:
        raise KeyError(f"{setting_name} is not a boolean column")
    return cast(bool, setting_database[setting_name][0])


@register_as_tool(visible_to=(RoleType.AGENT,))
def set_low_battery_mode_status(on: bool) -> None:
    """Enable / Disable low battery mode

    Args:
        on: If we want to turn on low battery mode

    Returns:

    Raises:
        ValueError: If low battery mode is already turned on / off
    """
    validate_type(on, "on", bool)

    set_boolean_settings(setting_name="low_battery_mode", on=on)
    # Automatically turn off other dependent services if low battery mode is on
    if on:
        for dependent_setting in ["cellular", "wifi", "location_service"]:
            try:
                set_boolean_settings(dependent_setting, on=False)
            except ValueError:
                pass


@register_as_tool(visible_to=(RoleType.AGENT,))
def get_low_battery_mode_status() -> bool:
    """Request low battery mode status

    Returns:
        Boolean indicating if the low battery mode is on
    """
    return get_boolean_settings("low_battery_mode")


@register_as_tool(visible_to=(RoleType.AGENT,))
def set_location_service_status(on: bool) -> None:
    """Enable / Disable location service

    Args:
        on: If we want to turn on location service

    Returns:

    Raises:
        ValueError:         If location service is already turned on / off
        PermissionError:    If low battery mode is on, in which case we are not allowed to turn on location service
    """
    if on and get_low_battery_mode_status():
        raise PermissionError(
            "Location service cannot be turned on in low battery mode"
        )
    set_boolean_settings(setting_name="location_service", on=on)


@register_as_tool(visible_to=(RoleType.AGENT,))
def get_location_service_status() -> bool:
    """Request location service status

    Returns:
        Boolean indicating if the location service is on
    """
    return get_boolean_settings("location_service")


@register_as_tool(visible_to=(RoleType.AGENT,))
def set_cellular_service_status(on: bool) -> None:
    """Enable / Disable cellular service

    Args:
        on: If we want to turn on cellular service

    Returns:

    Raises:
        ValueError:         If cellular service is already turned on / off
        PermissionError:    If low battery mode is on, in which case we are not allowed to turn on cellular service
    """
    validate_type(on, "on", bool)

    if on and get_low_battery_mode_status():
        raise PermissionError(
            "Cellular service cannot be turned on in low battery mode"
        )
    set_boolean_settings(setting_name="cellular", on=on)


@register_as_tool(visible_to=(RoleType.AGENT,))
def get_cellular_service_status() -> bool:
    """Request cellular service status

    Returns:
        Boolean indicating if the cellular service is on
    """
    return get_boolean_settings("cellular")


@register_as_tool(visible_to=(RoleType.AGENT,))
def set_wifi_status(on: bool) -> None:
    """Enable / Disable wifi

    Args:
        on: If we want to turn on wifi

    Returns:

    Raises:
        ValueError:         If wifi is already turned on / off
        PermissionError:    If low battery mode is on, in which case we are not allowed to turn on wifi
    """
    validate_type(on, "on", bool)

    if on and get_low_battery_mode_status():
        raise PermissionError("Wifi cannot be turned on in low battery mode")
    set_boolean_settings(setting_name="wifi", on=on)


@register_as_tool(visible_to=(RoleType.AGENT,))
def get_wifi_status() -> bool:
    """Request wifi status

    Returns:
        Boolean indicating if the wifi is on
    """
    return get_boolean_settings("wifi")


@register_as_tool(visible_to=(RoleType.AGENT,))
def get_current_location() -> Dict[Literal["latitude", "longitude"], float]:
    """Request current location latitude and longitude

    Returns:
        A dictionary of latitude and longitude

    Raises:
        PermissionError:    If location_service is not turned on, we are not allowed to access current location
    """
    if not get_location_service_status():
        raise PermissionError("Location service is not enabled.")
    current_context = get_current_context()
    setting_database = current_context.get_database(DatabaseNamespace.SETTING)
    return {
        "latitude": setting_database["latitude"][0],
        "longitude": setting_database["longitude"][0],
    }

