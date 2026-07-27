import streamlit as st
import googlemaps
import folium
from streamlit_folium import st_folium
import requests
import json
from datetime import datetime, timedelta
import time
from typing import Dict, List, Tuple, Optional
import re
import os
from dotenv import load_dotenv
import google.generativeai as genai


load_dotenv()

# Page config
st.set_page_config(
    page_title="🗺️ ConvoNav - Smart Navigation Assistant",
    page_icon="🗺️",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Custom CSS
st.markdown("""
<style>
    .main-header {
        font-size: 2.5rem;
        font-weight: bold;
        text-align: center;
        color: #1f77b4;
        margin-bottom: 2rem;
    }
    .chat-message {
        padding: 1rem;
        border-radius: 10px;
        margin: 0.5rem 0;
        max-width: 80%;
    }
    .user-message {
        background-color: #000F0F;
        margin-left: auto;
        text-align: right;
    }
    .assistant-message {
        background-color: #000000;
        margin-right: auto;
    }
    .route-info {
        background-color: #e8f5e8;
        padding: 1rem;
        border-radius: 8px;
        border-left: 4px solid #4caf50;
        margin: 1rem 0;
    }
    .traffic-alert {
        background-color: #fff3cd;
        padding: 0.8rem;
        border-radius: 6px;
        border-left: 4px solid #ffc107;
        margin: 0.5rem 0;
    }
    .error-message {
        background-color: #f8d7da;
        padding: 0.8rem;
        border-radius: 6px;
        border-left: 4px solid #dc3545;
        margin: 0.5rem 0;
    }
    .location-detected {
        background-color: #d4edda;
        padding: 0.8rem;
        border-radius: 6px;
        border-left: 4px solid #28a745;
        margin: 0.5rem 0;
    }
</style>
""", unsafe_allow_html=True)

class NavigationAssistant:
    def __init__(self):
        self.google_maps_key = os.getenv('GOOGLE_MAPS_API_KEY')
        self.gemini_key = os.getenv('GEMINI_API_KEY')
        self.gmaps = googlemaps.Client(key=self.google_maps_key)
        genai.configure(api_key=self.gemini_key)
        self.gemini_model = genai.GenerativeModel("gemini-2.5-flash")
        self.current_route = None
        self.current_route_data = None  # Full route data from Google Maps API
        self.route_history = []

    def extract_locations_from_query(self, query: str) -> Optional[Dict]:
        """Use LLM to extract 'from' and 'to' locations from natural language query"""
        prompt = f"""
        Analyze this navigation query and extract the origin (from) and destination (to) locations.
        Return ONLY a valid JSON object with this exact format:
        {{
            "from": "extracted_origin_location_or_null",
            "to": "extracted_destination_location_or_null",
            "has_navigation_intent": true_or_false
        }}

        Query: "{query}"

        Rules:
        - If no clear navigation intent is detected, set has_navigation_intent to false
        - If locations are not clear, use null for that field
        - Extract the most specific location mentions (addresses, landmarks, business names, etc.)
        - Common patterns: "from X to Y", "navigate to Y", "route to Y", "directions to Y", "go to Y"
        - Return ONLY the JSON, no other text

        Examples:
        "Navigate from Times Square to Central Park" -> {{"from": "Times Square", "to": "Central Park", "has_navigation_intent": true}}
        "How do I get to JFK Airport?" -> {{"from": null, "to": "JFK Airport", "has_navigation_intent": true}}
        "What's the weather like?" -> {{"from": null, "to": null, "has_navigation_intent": false}}
        """

        try:
            response = self.gemini_model.generate_content(prompt)
            result = response.text.strip()
            
            # Clean up the response to extract JSON, basically it is a regex expression, it removes or cleans the dict
            result = re.sub(r'^```json\s*', '', result)
            result = re.sub(r'\s*```$', '', result)
            result = result.strip()
            
            # Parse JSON
            location_data = json.loads(result)
            
            # Validate structure
            required_keys = ['from', 'to', 'has_navigation_intent']
            if all(key in location_data for key in required_keys):
                return location_data
            else:
                st.error("Invalid response structure from location extraction")
                return None
                # except is used to catch errors
        except json.JSONDecodeError as e:
            st.error(f"Failed to parse location data: {e}")
            st.error(f"Raw response: {result}")
            return None
        except Exception as e:
            st.error(f"Location extraction error: {e}")
            return None

    def geocode_location(self, location: str) -> Optional[Dict]:
        """Convert address/location to coordinates"""
        try:
            result = self.gmaps.geocode(location)
            if result:
                return {
                    'address': result[0]['formatted_address'],
                    'lat': result[0]['geometry']['location']['lat'],
                    'lng': result[0]['geometry']['location']['lng']
                }
        except Exception as e:
            st.error(f"Geocoding error: {e}")
        return None
    
    def get_optimized_route(
        self, 
        origin: str, 
        destination: str, 
        waypoints: List[str] = None,
        avoid_traffic: bool = True,
        travel_mode: str = 'driving'
    ) -> Optional[Dict]:
        """Get optimized route with real-time traffic and store full route data"""
        try:
            # Configure route options
            route_options = {
                'origin': origin,
                'destination': destination,
                'mode': travel_mode,
                'departure_time': datetime.now(),
                'traffic_model': 'best_guess' if avoid_traffic else 'optimistic',
                'optimize_waypoints': True if waypoints else False,
                'alternatives': True  # Get alternative routes
            }
            
            if waypoints:
                route_options['waypoints'] = waypoints
            
            # Get directions
            directions = self.gmaps.directions(**route_options)
            
            if directions:
                # Store full route data for LLM context
                self.current_route_data = directions
                
                route = directions[0]  # Primary route
                leg = route['legs'][0]
                
                route_info = {
                    'route': route,
                    'duration': leg['duration']['text'],
                    'duration_in_traffic': leg.get('duration_in_traffic', {}).get('text', 'N/A'),
                    'distance': leg['distance']['text'],
                    'start_address': leg['start_address'],
                    'end_address': leg['end_address'],
                    'steps': leg['steps'],
                    'overview_polyline': route['overview_polyline']['points'],
                    'warnings': route.get('warnings', []),
                    'copyrights': route.get('copyrights', ''),
                    'fare': route.get('fare', {}),
                    'alternative_routes': len(directions) - 1
                }
                
                self.current_route = route_info
                self.route_history.append(route_info)
                
                return route_info
                
        except Exception as e:
            st.error(f"Route calculation error: {e}")
        return None
    
    def get_nearby_places(self, location: str, place_type: str = 'gas_station', radius: int = 5000) -> List[Dict]:
        """Find nearby places of interest"""
        try:
            geocoded = self.geocode_location(location)
            if not geocoded:
                return []
            
            places = self.gmaps.places_nearby(
                location=(geocoded['lat'], geocoded['lng']),
                radius=radius,
                type=place_type
            )
            
            results = []
            for place in places.get('results', [])[:5]:  # Limit to 5 results
                results.append({
                    'name': place['name'],
                    'rating': place.get('rating', 'N/A'),
                    'address': place.get('vicinity', 'Address not available'),
                    'location': place['geometry']['location'],
                    'price_level': place.get('price_level', 'N/A'),
                    'types': place.get('types', [])
                })
            
            return results
            
        except Exception as e:
            st.error(f"Places search error: {e}")
        return []
    
    def get_traffic_conditions(self, route_info: Dict) -> Dict:
        """Analyze traffic conditions for the current route"""
        if not route_info:
            return {}
        
        normal_duration = route_info.get('duration', 'N/A')
        traffic_duration = route_info.get('duration_in_traffic', 'N/A')
        
        traffic_analysis = {
            'normal_time': normal_duration,
            'current_time': traffic_duration,
            'delay': 'Calculating...',
            'condition': 'Unknown'
        }
        
        # Simple traffic condition analysis
        if traffic_duration != 'N/A' and normal_duration != 'N/A':
            try:
                # Extract minutes from duration strings
                traffic_mins = self._extract_minutes(traffic_duration)
                normal_mins = self._extract_minutes(normal_duration)
                
                if traffic_mins and normal_mins:
                    delay = traffic_mins - normal_mins
                    traffic_analysis['delay'] = f"{delay} minutes" if delay > 0 else "No delay"
                    
                    if delay <= 5:
                        traffic_analysis['condition'] = "Light traffic"
                    elif delay <= 15:
                        traffic_analysis['condition'] = "Moderate traffic"
                    else:
                        traffic_analysis['condition'] = "Heavy traffic"
            except:
                pass
        
        return traffic_analysis
    
    def _extract_minutes(self, duration_str: str) -> Optional[int]:
        """Extract total minutes from duration string"""
        try:
            # Handle formats like "1 hour 30 mins", "30 mins", "2 hours"
            hours = re.findall(r'(\d+)\s*hour', duration_str)
            minutes = re.findall(r'(\d+)\s*min', duration_str)
            
            total_minutes = 0
            if hours:
                total_minutes += int(hours[0]) * 60
            if minutes:
                total_minutes += int(minutes[0])
            
            return total_minutes if total_minutes > 0 else None
        except:
            return None
    
    def generate_route_context(self) -> str:
        """Generate comprehensive context from current route data for LLM"""
        if not self.current_route_data:
            return "No current route data available."
        
        context_parts = []
        
        # Basic route information
        if self.current_route:
            context_parts.append(f"CURRENT ROUTE SUMMARY:")
            context_parts.append(f"- From: {self.current_route['start_address']}")
            context_parts.append(f"- To: {self.current_route['end_address']}")
            context_parts.append(f"- Distance: {self.current_route['distance']}")
            context_parts.append(f"- Duration: {self.current_route['duration']}")
            context_parts.append(f"- Duration with traffic: {self.current_route['duration_in_traffic']}")
            context_parts.append(f"- Alternative routes available: {self.current_route['alternative_routes']}")
            
            if self.current_route.get('warnings'):
                context_parts.append(f"- Warnings: {', '.join(self.current_route['warnings'])}")
        
        # Detailed route steps
        context_parts.append("\nDETAILED ROUTE STEPS:")
        for i, step in enumerate(self.current_route['steps'], 1):
            instruction = re.sub('<.*?>', '', step.get('html_instructions', 'No instruction'))
            distance = step.get('distance', {}).get('text', 'Unknown')
            duration = step.get('duration', {}).get('text', 'Unknown')
            context_parts.append(f"{i}. {instruction} ({distance}, {duration})")
        
        # Alternative routes summary
        if len(self.current_route_data) > 1:
            context_parts.append("\nALTERNATIVE ROUTES:")
            for i, alt_route in enumerate(self.current_route_data[1:], 2):
                alt_leg = alt_route['legs'][0]
                context_parts.append(f"Route {i}: {alt_leg['distance']['text']}, {alt_leg['duration']['text']}")
                if alt_leg.get('duration_in_traffic'):
                    context_parts.append(f"  With traffic: {alt_leg['duration_in_traffic']['text']}")
        
        return "\n".join(context_parts)
    
    def process_navigation_query(self, query: str) -> Tuple[str, Optional[Dict]]:
        """
        Enhanced query processing with location detection and route planning
        Returns: (response_text, location_data)
        """
        try:
            # Step 1: Extract locations from query
            location_data = self.extract_locations_from_query(query)
            
            if not location_data:
                return "I couldn't understand your request. Please try rephrasing your navigation query.", None
            
            # Step 2: Handle navigation intent
            if location_data.get('has_navigation_intent', False):
                from_location = location_data.get('from')
                to_location = location_data.get('to')
                
                # If we have both locations, plan route
                if from_location and to_location:
                    route_info = self.get_optimized_route(from_location, to_location)
                    if route_info:
                        response = f"✅ Route planned from {from_location} to {to_location}!\n\n"
                        response += f"📍 Distance: {route_info['distance']}\n"
                        response += f"⏰ Duration: {route_info['duration']}\n"
                        response += f"🚦 With traffic: {route_info['duration_in_traffic']}\n"
                        
                        if route_info.get('warnings'):
                            response += f"⚠️ Warnings: {', '.join(route_info['warnings'])}\n"
                        
                        return response, location_data
                    else:
                        return f"❌ Sorry, I couldn't find a route from {from_location} to {to_location}.", location_data
                
                # If we only have destination, ask for origin
                elif to_location and not from_location:
                    return f"🎯 I can help you get to {to_location}! Where would you like to start from?", location_data
                
                # If we only have origin, ask for destination
                elif from_location and not to_location:
                    return f"🚀 Starting from {from_location} - where would you like to go?", location_data
            
            # Step 3: Generate response with full route context
            route_context = self.generate_route_context()
            
            system_prompt = f"""You are ConvoNav, a helpful navigation assistant. 

            Current Route Context:
            {route_context}

            User Query: {query}

            Provide a helpful, accurate response based on the current route data. If you need to reference specific route information, use the context above. Be conversational and helpful."""
            
            response = self.gemini_model.generate_content(system_prompt)
            return response.text.strip(), location_data
            
        except Exception as e:
            return f"❌ I encountered an error processing your request: {e}", None
    
    def handle_special_queries(self, query: str, location_data: Dict = None) -> Optional[str]:
        """Handle special query types like finding nearby places"""
        query_lower = query.lower()
        
        # Nearby places queries
        place_keywords = {
            'gas': 'gas_station',
            'fuel': 'gas_station',
            'food': 'restaurant',
            'restaurant': 'restaurant',
            'eat': 'restaurant',
            'hotel': 'lodging',
            'stay': 'lodging',
            'hospital': 'hospital',
            'medical': 'hospital',
            'bank': 'bank',
            'atm': 'atm',
            'shop': 'store',
            'store': 'store'
        }
        
        if 'nearby' in query_lower or 'near' in query_lower or 'find' in query_lower:
            place_type = 'gas_station'  # default
            place_name = 'gas stations'
            
            for keyword, ptype in place_keywords.items():
                if keyword in query_lower:
                    place_type = ptype
                    place_name = keyword + 's' if not keyword.endswith('s') else keyword
                    break
            
            if self.current_route:
                start_addr = self.current_route.get('start_address', '')
                nearby_places = self.get_nearby_places(start_addr, place_type)
                
                if nearby_places:
                    response = f"🔍 Found {place_name} near your route:\n\n"
                    for place in nearby_places:
                        rating_text = f" (⭐ {place['rating']})" if place['rating'] != 'N/A' else ""
                        response += f"📍 **{place['name']}**{rating_text}\n"
                        response += f"   📧 {place['address']}\n\n"
                    return response
                else:
                    return f"❌ Sorry, I couldn't find any {place_name} near your current route."
            else:
                return f"🎯 To find {place_name}, please first plan a route or specify a location."
        
        return None

def create_route_map(route_info: Dict, width: int = 700, height: int = 500):
    """Create an interactive map with the route"""
    if not route_info:
        return None
    
    # Get the first step to center the map
    steps = route_info.get('steps', [])
    if not steps:
        return None
    
    start_location = steps[0]['start_location']
    center_lat = start_location['lat']
    center_lng = start_location['lng']
    
    # Create map
    m = folium.Map(
        location=[center_lat, center_lng],
        zoom_start=12,
        width=width,
        height=height
    )
    
    # Add route markers
    folium.Marker(
        [start_location['lat'], start_location['lng']],
        popup=f"Start: {route_info.get('start_address', 'Origin')}",
        icon=folium.Icon(color='green', icon='play')
    ).add_to(m)
    
    end_location = steps[-1]['end_location']
    folium.Marker(
        [end_location['lat'], end_location['lng']],
        popup=f"End: {route_info.get('end_address', 'Destination')}",
        icon=folium.Icon(color='red', icon='stop')
    ).add_to(m)
    
    # Add route polyline
    route_coordinates = []
    for step in steps:
        start_loc = step['start_location']
        end_loc = step['end_location']
        route_coordinates.append([start_loc['lat'], start_loc['lng']])
        route_coordinates.append([end_loc['lat'], end_loc['lng']])
    
    if route_coordinates:
        folium.PolyLine(
            route_coordinates,
            weight=5,
            color='blue',
            opacity=0.8
        ).add_to(m)
    
    return m

def main():
    st.markdown("<h1 class='main-header'>🗺️ ConvoNav - Smart Navigation Assistant</h1>", unsafe_allow_html=True)
    
    # Sidebar for API keys and settings
    with st.sidebar:
        st.header("🔧 Configuration")
        
        # API Key status
        if os.getenv('GOOGLE_MAPS_API_KEY') and os.getenv('GEMINI_API_KEY'):
            st.success("✅ API Keys configured")
        else:
            st.error("❌ Please configure API keys in .env file")
        
        st.header("🚗 Navigation Settings")
        travel_mode = st.selectbox(
            "Travel Mode",
            ["driving", "walking", "bicycling", "transit"],
            help="Select your preferred mode of transportation"
        )
        
        avoid_traffic = st.checkbox("Avoid Traffic", value=True)
        
        st.header("📍 Quick Actions")
        if st.button("📍 Get Current Location"):
            st.info("Location services would be enabled in a full deployment")
        
        if st.button("🗂️ View Route History"):
            st.session_state.show_history = True
    
    # Initialize session state
    if 'nav_assistant' not in st.session_state:
        st.session_state.nav_assistant = NavigationAssistant()
    
    if 'chat_history' not in st.session_state:
        st.session_state.chat_history = []
    
    if 'current_route' not in st.session_state:
        st.session_state.current_route = None
    
    # Main interface
    col1, col2 = st.columns([1, 1])
    
    with col1:
        st.header("🗺️ Route Planning")
        
        with st.form("route_form"):
            origin = st.text_input("📍 From", placeholder="Enter starting location")
            destination = st.text_input("🏁 To", placeholder="Enter destination")
            
            # Advanced options
            with st.expander("Advanced Options"):
                waypoints_input = st.text_area(
                    "Waypoints (one per line)",
                    placeholder="Optional stops along the route"
                )
                
                departure_time = st.selectbox(
                    "Departure Time",
                    ["Now", "In 1 hour", "Tomorrow morning", "Custom"]
                )
            
            submit_route = st.form_submit_button("🚀 Plan Route", type="primary")
        
        if submit_route and origin and destination:
            with st.spinner("Planning your optimal route..."):
                waypoints = []
                if waypoints_input.strip():
                    waypoints = [wp.strip() for wp in waypoints_input.split('\n') if wp.strip()]
                
                route_info = st.session_state.nav_assistant.get_optimized_route(
                    origin, destination, waypoints, avoid_traffic, travel_mode
                )
                
                if route_info:
                    st.session_state.current_route = route_info
                    st.success("✅ Route planned successfully!")
                    
                    # Add route planning to chat history
                    st.session_state.chat_history.append({
                        'role': 'user', 
                        'content': f"Plan route from {origin} to {destination}"
                    })
                    st.session_state.chat_history.append({
                        'role': 'assistant', 
                        'content': f"✅ Route planned! Distance: {route_info['distance']}, Duration: {route_info['duration']}"
                    })
                else:
                    st.error("❌ Unable to plan route. Please check your locations.")
    
    with col2:
        st.header("💬 Navigation Assistant")
        
        # Display chat history
        for message in st.session_state.chat_history:
            if message['role'] == 'user':
                st.markdown(f"""
                <div class="chat-message user-message">
                    <strong>You:</strong> {message['content']}
                </div>
                """, unsafe_allow_html=True)
            else:
                st.markdown(f"""
                <div class="chat-message assistant-message">
                    <strong>Assistant:</strong> {message['content']}
                </div>
                """, unsafe_allow_html=True)
        
        # Chat input with form to prevent continuous rerunning
        with st.form("chat_form", clear_on_submit=True):
            user_input = st.text_input(
                "Ask me anything about navigation...",
                placeholder="e.g., 'Navigate from Times Square to Central Park', 'Find gas stations nearby', 'What's the traffic like?'",
                label_visibility="collapsed"
            )
            submitted = st.form_submit_button("Send")
        
        if submitted and user_input.strip():
            # Add user message to history
            st.session_state.chat_history.append({'role': 'user', 'content': user_input})
            
            # Process the query with enhanced location detection
            response, location_data = st.session_state.nav_assistant.process_navigation_query(user_input)
            
            # Handle special queries (nearby places, etc.)
            special_response = st.session_state.nav_assistant.handle_special_queries(user_input, location_data)
            if special_response:
                response += "\n\n" + special_response
            
            # Show location detection if successful
            if location_data and location_data.get('has_navigation_intent'):
                from_loc = location_data.get('from')
                to_loc = location_data.get('to')
                if from_loc or to_loc:
                    detection_msg = "🎯 **Locations detected:** "
                    if from_loc:
                        detection_msg += f"From: {from_loc} "
                    if to_loc:
                        detection_msg += f"To: {to_loc}"
                    
                    st.markdown(f"""
                    <div class="location-detected">
                        {detection_msg}
                    </div>
                    """, unsafe_allow_html=True)
            
            # Update current route if a new route was planned
            if st.session_state.nav_assistant.current_route:
                st.session_state.current_route = st.session_state.nav_assistant.current_route
            
            # Add assistant response to history
            st.session_state.chat_history.append({'role': 'assistant', 'content': response})
            
            # Rerun to update the display
            st.rerun()
    
    # Display current route information
    if st.session_state.current_route:
        st.header("🛣️ Current Route")
        
        route_info = st.session_state.current_route
        traffic_info = st.session_state.nav_assistant.get_traffic_conditions(route_info)
        
        # Route summary
        col1, col2, col3, col4 = st.columns(4)
        
        with col1:
            st.metric("Distance", route_info.get('distance', 'N/A'))
        
        with col2:
            st.metric("Duration", route_info.get('duration', 'N/A'))
        
        with col3:
            st.metric("With Traffic", route_info.get('duration_in_traffic', 'N/A'))
        
        with col4:
            st.metric("Traffic Delay", traffic_info.get('delay', 'N/A'))
        
        # Traffic condition alert
        condition = traffic_info.get('condition', 'Unknown')
        if condition == 'Heavy traffic':
            st.markdown(f"""
            <div class="traffic-alert">
                <strong>⚠️ Traffic Alert:</strong> {condition} detected on your route. 
                Consider asking for alternative routes.
            </div>
            """, unsafe_allow_html=True)
        elif condition == 'Moderate traffic':
            st.markdown(f"""
            <div class="traffic-alert">
                <strong>🟡 Traffic Notice:</strong> {condition} on your route.
            </div>
            """, unsafe_allow_html=True)
        
        # Alternative routes info
        if route_info.get('alternative_routes', 0) > 0:
            st.info(f"💡 {route_info['alternative_routes']} alternative route(s) available. Ask me about them!")
        
        # Display map
        st.subheader("📍 Route Map")
        route_map = create_route_map(route_info)
        if route_map:
            map_data = st_folium(route_map, width=700, height=500)
        
        # Route details expander
        with st.expander("📋 Detailed Directions"):
            steps = route_info.get('steps', [])
            for i, step in enumerate(steps, 1):
                instruction = step.get('html_instructions', 'No instruction available')
                # Remove HTML tags for display
                instruction = re.sub('<.*?>', '', instruction)
                distance = step.get('distance', {}).get('text', 'Unknown distance')
                duration = step.get('duration', {}).get('text', 'Unknown duration')
                
                st.write(f"**Step {i}:** {instruction}")
                st.write(f"↳ Distance: {distance}, Duration: {duration}")
                st.divider()
    
    # Quick action buttons
    st.header("⚡ Quick Actions")
    col1, col2, col3, col4 = st.columns(4)
    
    with col1:
        if st.button("⛽ Find Gas Stations"):
            st.session_state.chat_history.append({'role': 'user', 'content': 'Find nearby gas stations'})
            st.rerun()
    
    with col2:
        if st.button("🍽️ Find Restaurants"):
            st.session_state.chat_history.append({'role': 'user', 'content': 'Find nearby restaurants'})
            st.rerun()
    
    with col3:
        if st.button("🚨 Check Traffic"):
            st.session_state.chat_history.append({'role': 'user', 'content': 'What are the current traffic conditions?'})
            st.rerun()
    
    with col4:
        if st.button("🔄 Alternative Routes"):
            st.session_state.chat_history.append({'role': 'user', 'content': 'Show me alternative routes'})
            st.rerun()

if __name__ == "__main__":
    main()