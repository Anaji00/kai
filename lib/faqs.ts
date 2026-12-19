// Shared by the FAQ section and the FAQ structured data in app/layout.tsx.

export interface FAQItem {
  question: string;
  answer: string;
  category:
    | "Philosophy"
    | "Experience"
    | "Travel Expertise"
    | "Cultural Connection"
    | "Travel Planning"
    | "Wellness & Dining";
}

export const FAQS: FAQItem[] = [
  {
    category: "Philosophy",
    question: "How does Kai differ from typical wellness or yoga retreats?",
    answer:
      "Kai is where wellness meets the art of travel. We bring together mindful movement, cultural discovery, and meaningful connection. As travel advisors, we know the destinations we take you to and use our industry relationships & local connections to create experiences that go beyond the ordinary. From flights and accommodations to transportation and thoughtfully curated activities, we take care of the details so you don’t have to. And throughout the journey, you have a travel team in your corner, making sure you feel supported every step of the way. It’s more than a retreat; it’s an opportunity to experience somewhere new while reconnecting with yourself and the world around you.",
  },
  {
    category: "Experience",
    question: "Do I need previous experience in yoga, breathwork, or sound baths?",
    answer:
      "Not at all! Every session meets your body exactly where it is, whether you’re an experienced practitioner or trying something for the first time. All sessions are guided and accessible to everyone. Sound baths are completely optional, and participation is always your choice.",
  },
  {
    category: "Travel Expertise",
    question: "How does Grand Travel & Cruise secure the best rates?",
    answer:
      "With over 35 years of industry experience, Grand Travel & Cruise is an established, locally owned brick-and-mortar travel agency in Sugar Land, Texas. Our longstanding industry relationships, destination knowledge, and trusted partnerships allow us to deliver exceptional value and thoughtfully selected experiences.",
  },
  {
    category: "Cultural Connection",
    question: "How do Kai retreats connect guests with authentic local customs and culture?",
    answer:
      "As travel advisors, we bring destination knowledge and established local relationships into every retreat. We thoughtfully weave local traditions, cultural experiences, and meaningful connections into each itinerary, allowing guests to experience a destination beyond the typical tourist perspective.",
  },
  {
    category: "Travel Planning",
    question: "How does travel booking and flight coordination work?",
    answer:
      "We handle everything from A to Z, including flights, accommodations, and ground transportation. Your travel arrangements are thoughtfully coordinated and organized into one seamless retreat experience.",
  },
  {
    category: "Wellness & Dining",
    question: "Can dietary preferences, allergies, or restrictions be accommodated?",
    answer:
      "Absolutely! Before arrival, every guest completes a comprehensive wellness and dietary intake form. We share relevant preferences and dietary needs with our destination partners in advance to help ensure a comfortable and accommodating experience.",
  },
];
