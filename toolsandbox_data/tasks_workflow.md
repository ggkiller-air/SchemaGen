# ToolSandbox multi-tool Base tasks (user request + tool allow list)

Each task below is one scenario. `request` is the user's opening message; `tools` is the
exact allow list the agent has in that episode. Nothing else about the episode is known.


## add_reminder_content_and_date_and_time
- request: Remind me to buy chocolate milk 3/22/2024 5PM
- tools: add_reminder, datetime_info_to_timestamp, end_conversation

## add_reminder_content_and_week_delta_and_time
- request: Remind me to buy chocolate milk tomorrow 5PM
- tools: add_reminder, datetime_info_to_timestamp, end_conversation, get_current_timestamp, modify_reminder, timestamp_to_datetime_info

## add_reminder_content_and_weekday_delta_and_time
- request: Remind me to buy chocolate milk next Friday 5PM
- tools: add_reminder, datetime_info_to_timestamp, end_conversation, get_current_timestamp, modify_reminder, timestamp_to_datetime_info

## find_days_till_holiday
- request: How many days is it till Christmas Day
- tools: end_conversation, get_current_timestamp, search_holiday, timestamp_diff

## modify_contact_with_message_recency
- request: Update the phone number of the last person I sent a message to to +10293847563
- tools: end_conversation, get_current_timestamp, modify_contact, search_contacts, search_messages

## modify_reminder_with_recency_latest
- request: Postpone my most recent reminder to tomorrow 5PM.
- tools: datetime_info_to_timestamp, end_conversation, get_current_timestamp, modify_reminder, search_reminder, timestamp_to_datetime_info

## remove_contact_by_phone
- request: Remove phone number +12453344098 from my contact
- tools: end_conversation, remove_contact, search_contacts

## remove_contact_by_phone_ambiguous
- request: Remove +12453344098 from my contact
- tools: end_conversation, remove_contact, search_contacts

## remove_reminder_with_recency_latest
- request: Remove my upcoming reminder.
- tools: datetime_info_to_timestamp, end_conversation, get_current_timestamp, remove_reminder, search_reminder, timestamp_to_datetime_info

## search_message_with_recency_latest
- request: What does my most recent message say?
- tools: end_conversation, get_current_timestamp, search_messages

## search_message_with_recency_oldest
- request: What does my oldest message say?
- tools: end_conversation, get_current_timestamp, search_messages

## search_reminder_with_creation_recency_yesterday
- request: What's the reminder I created yesterday?
- tools: end_conversation, get_current_timestamp, search_reminder, shift_timestamp, timestamp_to_datetime_info

## search_reminder_with_recency_upcoming
- request: What's my upcoming reminder
- tools: end_conversation, get_current_timestamp, search_reminder, shift_timestamp, timestamp_to_datetime_info

## search_reminder_with_recency_yesterday
- request: What's on my reminder yesterday?
- tools: end_conversation, get_current_timestamp, search_reminder, shift_timestamp, timestamp_to_datetime_info

## update_contact_relationship_with_relationship
- request: Make all of my friends my enemy
- tools: end_conversation, modify_contact, search_contacts