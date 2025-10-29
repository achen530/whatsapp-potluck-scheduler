from flask import Flask, request
from twilio.twiml.messaging_response import MessagingResponse
from twilio.rest import Client
import os
import json
from datetime import datetime, timedelta
from openai import OpenAI
from google.oauth2 import service_account
from googleapiclient.discovery import build

app = Flask(__name__)

# Configuration from environment variables
OPENAI_API_KEY = os.environ.get('OPENAI_API_KEY')
TWILIO_ACCOUNT_SID = os.environ.get('TWILIO_ACCOUNT_SID')
TWILIO_AUTH_TOKEN = os.environ.get('TWILIO_AUTH_TOKEN')
TWILIO_PHONE_NUMBER = os.environ.get('TWILIO_PHONE_NUMBER')
GOOGLE_CLIENT_SECRET_JSON = os.environ.get('GOOGLE_CLIENT_SECRET_JSON')

# Potluck rotation configuration
POTLUCK_ROTATION = [
    {
        "week": 1,
        "meat": "Alicia/Andrew",
        "veggies": "Sharalyn/Chris", 
        "carb": "Sharlene/Justin"
    },
    {
        "week": 2,
        "meat": "Sharlene/Justin",
        "veggies": "Alicia/Andrew",
        "carb": "Sharalyn/Chris"
    },
    {
        "week": 3,
        "meat": "Sharalyn/Chris",
        "veggies": "Sharlene/Justin",
        "carb": "Alicia/Andrew"
    }
]

# Conversation state storage (in production, use a database)
conversation_state = {}

def get_calendar_service():
    """Initialize Google Calendar API service using service account"""
    try:
        credentials_dict = json.loads(GOOGLE_CLIENT_SECRET_JSON)
        credentials = service_account.Credentials.from_service_account_info(
            credentials_dict,
            scopes=['https://www.googleapis.com/auth/calendar']
        )
        return build('calendar', 'v3', credentials=credentials)
    except Exception as e:
        print(f"Error initializing calendar service: {e}")
        return None

def get_last_potluck_event():
    """Get the most recent potluck event from calendar"""
    try:
        service = get_calendar_service()
        if not service:
            return None
        
        # Search for past events with "Weekly Potluck Party" in the title
        now = datetime.now()
        three_months_ago = now - timedelta(days=90)
        
        events_result = service.events().list(
            calendarId='primary',
            timeMin=three_months_ago.isoformat() + 'Z',
            timeMax=now.isoformat() + 'Z',
            q='Weekly Potluck Party',
            singleEvents=True,
            orderBy='startTime'
        ).execute()
        
        events = events_result.get('items', [])
        
        # Return the most recent event
        if events:
            return events[-1]
        return None
    except Exception as e:
        print(f"Error getting last potluck event: {e}")
        return None

def extract_rotation_week_from_event(event):
    """Extract the rotation week number from a calendar event"""
    try:
        # Check extended properties first (most reliable)
        extended_props = event.get('extendedProperties', {}).get('private', {})
        if 'rotation_week' in extended_props:
            return int(extended_props['rotation_week'])
        
        # Fallback: parse from description
        description = event.get('description', '')
        for i, rotation in enumerate(POTLUCK_ROTATION):
            # Check if the rotation pattern matches
            if (rotation['carb'] in description and 
                rotation['meat'] in description and 
                rotation['veggies'] in description):
                return rotation['week']
        
        return None
    except Exception as e:
        print(f"Error extracting rotation week: {e}")
        return None

def get_next_rotation_week():
    """Determine the next rotation week based on the last event"""
    last_event = get_last_potluck_event()
    
    if last_event:
        last_week = extract_rotation_week_from_event(last_event)
        if last_week:
            # Increment and wrap around (1 -> 2 -> 3 -> 1)
            next_week = (last_week % 3) + 1
            print(f"Last rotation was week {last_week}, next is week {next_week}")
            return next_week
    
    # Default to week 1 if no previous event found
    print("No previous potluck found, starting with week 1")
    return 1

def get_potluck_assignment():
    """Get the next potluck assignment based on rotation history"""
    next_week = get_next_rotation_week()
    
    # Find the rotation for this week (weeks are 1-indexed)
    for rotation in POTLUCK_ROTATION:
        if rotation['week'] == next_week:
            return rotation
    
    # Fallback to week 1
    return POTLUCK_ROTATION[0]

def get_free_weekend_slots(weeks_ahead=4):
    """Get free Friday/Saturday evening slots (5-8:30pm) for the next N weeks"""
    try:
        service = get_calendar_service()
        if not service:
            return []
        
        now = datetime.now()
        slots = []
        
        for week in range(weeks_ahead):
            # Check Friday
            days_until_friday = (4 - now.weekday()) % 7
            if days_until_friday == 0 and now.hour >= 17:
                days_until_friday = 7
            friday = now + timedelta(days=days_until_friday + (week * 7))
            
            # Check Saturday
            saturday = friday + timedelta(days=1)
            
            for day in [friday, saturday]:
                start_time = day.replace(hour=17, minute=0, second=0, microsecond=0)
                end_time = day.replace(hour=20, minute=30, second=0, microsecond=0)
                
                # Check if slot is free
                events_result = service.events().list(
                    calendarId='primary',
                    timeMin=start_time.isoformat() + 'Z',
                    timeMax=end_time.isoformat() + 'Z',
                    singleEvents=True
                ).execute()
                
                events = events_result.get('items', [])
                
                if not events:
                    slots.append({
                        'date': day.strftime('%A, %B %d'),
                        'time': '5:00 PM - 8:30 PM',
                        'datetime': start_time
                    })
        
        return slots
    except Exception as e:
        print(f"Error getting calendar slots: {e}")
        return []

def create_calendar_event(event_datetime, potluck_assignment):
    """Create calendar event with potluck details"""
    try:
        service = get_calendar_service()
        if not service:
            return False
        
        start_time = event_datetime
        end_time = event_datetime + timedelta(hours=3, minutes=30)
        
        description = f"""Weekly Potluck Party

Potluck Assignments (Week {potluck_assignment['week']}):
🍞 Carb/Other: {potluck_assignment['carb']}
🍖 Meat: {potluck_assignment['meat']}
🥗 Veggies: {potluck_assignment['veggies']}

Families attending:
• Alicia & Andrew
• Sharalyn & Chris  
• Sharlene & Justin"""
        
        event = {
            'summary': 'Weekly Potluck Party',
            'description': description,
            'start': {
                'dateTime': start_time.isoformat(),
                'timeZone': 'America/Los_Angeles',
            },
            'end': {
                'dateTime': end_time.isoformat(),
                'timeZone': 'America/Los_Angeles',
            },
            'extendedProperties': {
                'private': {
                    'rotation_week': str(potluck_assignment['week']),
                    'event_type': 'weekly_potluck'
                }
            },
            'reminders': {
                'useDefault': False,
                'overrides': [
                    {'method': 'popup', 'minutes': 24 * 60},  # 1 day before
                    {'method': 'popup', 'minutes': 60},  # 1 hour before
                ],
            },
        }
        
        created_event = service.events().insert(calendarId='primary', body=event).execute()
        return created_event.get('htmlLink')
    except Exception as e:
        print(f"Error creating calendar event: {e}")
        return None

def send_whatsapp_message(to_number, message):
    """Send a WhatsApp message via Twilio"""
    try:
        client = Client(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)
        message = client.messages.create(
            from_=f'whatsapp:{TWILIO_PHONE_NUMBER}',
            body=message,
            to=to_number
        )
        return True
    except Exception as e:
        print(f"Error sending WhatsApp message: {e}")
        return False

def ask_openai(messages, context_data=None):
    """Send conversation to OpenAI with optional context"""
    try:
        client = OpenAI(api_key=OPENAI_API_KEY)
        
        context_info = ""
        if context_data:
            if 'free_slots' in context_data:
                slots_text = "\n".join([f"• {slot['date']}" for slot in context_data['free_slots']])
                context_info += f"\n\nAvailable weekend slots:\n{slots_text}"
            
            if 'next_rotation' in context_data:
                rot = context_data['next_rotation']
                context_info += f"\n\nNext potluck rotation (Week {rot['week']}):\n"
                context_info += f"🍞 Carb/Other: {rot['carb']}\n"
                context_info += f"🍖 Meat: {rot['meat']}\n"
                context_info += f"🥗 Veggies: {rot['veggies']}"
        
        system_prompt = f"""You are a helpful scheduling assistant for a weekly potluck party among three families.

Key information:
- Party time: 5:00 PM - 8:30 PM on Friday or Saturday evenings
- Families: Alicia/Andrew, Sharalyn/Chris, Sharlene/Justin
- All families must confirm availability before scheduling
- If one family can't make it, skip that weekend
- The potluck has a rotating assignment system that continues from the last event

Current date: {datetime.now().strftime('%A, %B %d, %Y')}{context_info}

Your tasks:
1. Help coordinate finding a good date
2. Track which families have responded  
3. Once all families confirm, ask if they want to create the calendar event
4. When creating the event, include the potluck rotation assignments
5. Be friendly and conversational

Keep responses concise (this is WhatsApp). Use emojis sparingly."""

        response = client.chat.completions.create(
            model="gpt-4o",
            messages=[
                {"role": "system", "content": system_prompt},
                *messages
            ],
            temperature=0.7,
            max_tokens=350
        )
        
        return response.choices[0].message.content
    except Exception as e:
        print(f"Error calling OpenAI: {e}")
        return "Sorry, I'm having trouble processing that right now. Please try again."

@app.route('/webhook', methods=['POST'])
def webhook():
    """Twilio webhook endpoint - receives incoming WhatsApp messages"""
    incoming_msg = request.values.get('Body', '').strip()
    from_number = request.values.get('From', '')
    
    print(f"Received message from {from_number}: {incoming_msg}")
    
    # Get or initialize conversation history for this chat
    chat_id = from_number
    if chat_id not in conversation_state:
        conversation_state[chat_id] = {
            'messages': [],
            'pending_event': None,
            'confirmed_families': set()
        }
    
    state = conversation_state[chat_id]
    
    # Add user message to history
    state['messages'].append({"role": "user", "content": incoming_msg})
    
    # Check for scheduling/planning intent
    scheduling_keywords = ['schedule', 'plan', 'potluck', 'party', 'weekend', 'friday', 'saturday', 'when']
    is_scheduling = any(keyword in incoming_msg.lower() for keyword in scheduling_keywords)
    
    # Check for event creation confirmation
    create_keywords = ['create', 'add', 'schedule it', 'book it', 'make it']
    is_create_request = any(keyword in incoming_msg.lower() for keyword in create_keywords)
    
    # Prepare context data
    context_data = {}
    
    # If discussing scheduling, get available slots and next rotation
    if is_scheduling:
        free_slots = get_free_weekend_slots()
        if free_slots:
            context_data['free_slots'] = free_slots
        
        next_rotation = get_potluck_assignment()
        context_data['next_rotation'] = next_rotation
        
        # Store for potential event creation
        state['pending_event'] = {
            'slots': free_slots,
            'rotation': next_rotation
        }
    
    # If user wants to create the event
    if is_create_request and state.get('pending_event'):
        # Extract date from message or use first available slot
        pending = state['pending_event']
        
        if pending['slots']:
            # For MVP, use the first available slot or parse from message
            event_datetime = pending['slots'][0]['datetime']
            rotation = pending['rotation']
            
            # Create the calendar event
            event_link = create_calendar_event(event_datetime, rotation)
            
            if event_link:
                response_text = f"✅ Event created! {event_datetime.strftime('%A, %B %d at %I:%M %p')}\n\n"
                response_text += f"Potluck assignments (Week {rotation['week']}):\n"
                response_text += f"🍞 {rotation['carb']}\n"
                response_text += f"🍖 {rotation['meat']}\n"
                response_text += f"🥗 {rotation['veggies']}\n\n"
                response_text += f"Calendar: {event_link}"
                
                # Clear pending event
                state['pending_event'] = None
                state['messages'] = []  # Reset conversation
            else:
                response_text = "Sorry, I had trouble creating the calendar event. Please try again."
        else:
            response_text = "I don't have a date selected yet. Which weekend works for everyone?"
    else:
        # Get AI response
        response_text = ask_openai(state['messages'], context_data)
        state['messages'].append({"role": "assistant", "content": response_text})
    
    # Keep conversation history manageable (last 10 messages)
    if len(state['messages']) > 20:
        state['messages'] = state['messages'][-20:]
    
    # Create Twilio response
    resp = MessagingResponse()
    resp.message(response_text)
    
    return str(resp)

@app.route('/health', methods=['GET'])
def health():
    """Health check endpoint"""
    return {'status': 'healthy', 'timestamp': datetime.now().isoformat()}

@app.route('/', methods=['GET'])
def home():
    """Home page"""
    last_event = get_last_potluck_event()
    next_rotation = get_potluck_assignment()
    
    last_rotation_info = "None found"
    if last_event:
        last_week = extract_rotation_week_from_event(last_event)
        last_rotation_info = f"Week {last_week}" if last_week else "Could not determine"
    
    return f'''
    <h1>WhatsApp Potluck Scheduler</h1>
    <p>Status: ✅ Running</p>
    <p>Last Potluck Rotation: {last_rotation_info}</p>
    <p>Next Potluck Rotation: Week {next_rotation['week']}</p>
    <ul>
        <li>🍞 Carb/Other: {next_rotation['carb']}</li>
        <li>🍖 Meat: {next_rotation['meat']}</li>
        <li>🥗 Veggies: {next_rotation['veggies']}</li>
    </ul>
    <p>Webhook endpoint: /webhook</p>
    <p>Health check: /health</p>
    '''

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=True)