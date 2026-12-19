export interface RetreatItineraryDay {
  day: string;
  title: string;
  highlights: string[];
}

export interface RetreatWeatherProfile {
  targetWindow: string;
  avgHighF: number;
  avgLowF: number;
  avgHighC: number;
  avgLowC: number;
  humidity: string;
  oceanTempF: number;
  oceanTempC: number;
  rainDays: string;
  uvIndex: string;
  climateClassification: string;
  climateSummary: string;
  historicalPattern: string;
  weatherModelNote: string;
  whatToWear: {
    morningPractice: string;
    daytimeExcursion: string;
    eveningDining: string;
  };
  whatToPack: string[];
}

export interface Retreat {
  id: string;
  slug: string;
  title: string;
  destination: string;
  country: string;
  locationDetails: string;
  dates: string;
  startDate?: string;
  endDate?: string;
  year: number;
  season?: string;
  duration: string;
  spotsTotal: number;
  spotsRemaining: number;
  investmentStarting: string;
  tagline: string;
  description: string;
  clinicalFocus: string[];
  somaticPractices: string[];
  culturalIntegrations?: string[];
  weatherProfile?: RetreatWeatherProfile;
  inclusions: string[];
  accommodations: string;
  heroImage: string;
  gallery: string[];
  schedule: RetreatItineraryDay[];
  /** Booking-form labels for each room preference value, when a resort names its rooms differently. */
  roomLabels?: Partial<Record<"private-suite" | "shared-luxury" | "flexible", string>>;
  featured?: boolean;
  status: "open" | "waitlist" | "few-spots" | "coming-soon" | "completed";
}

export type RoomTier = "private-suite" | "shared-luxury" | "flexible";

export interface SuggestedRetreatPlan {
  summary: string;
  peaceAndPiecesThesis: string;
  recommendedSanctuary: string;
  recommendedRoom: string;
  dailyRhythm: string[];
  culturalHighlights: string[];
  weatherAndPacking: string[];
  travelLogisticsNote: string;
  clinicalAndEnduranceNotes: string;
  routedTo: string[];
  generatedBy: string;
}

export interface BookingFormState {
  success: boolean;
  message: string;
  errors?: Record<string, string[]>;
  bookingReference?: string;
  suggestedPlan?: SuggestedRetreatPlan;
  waiverSignedBy?: string;
  waiverSignedAt?: string;
  routedEmails?: string[];
}
