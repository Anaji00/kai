"use client";
import React, { useState, useEffect, useCallback } from "react";
import {
  Sun,
  CloudSun,
  Droplets,
  Wind,
  Sparkles,
  Clock,
  HeartPulse,
  RefreshCw,
  CheckCircle2,
  ShieldCheck,
  Shirt,
  Briefcase,
  Thermometer,
  Calendar,
  Copy,
  Check,
  Waves,
  Compass,
  Plus,
} from "lucide-react";
import {
  WeatherForecast,
  HistoricalWeatherResponse,
  fetchSanctuaryWeather,
  fetchHistoricalWeatherPatterns,
} from "@/lib/sidecar-api";
import { RETREATS } from "@/lib/retreats";
import { STAFF_PLACES } from "@/lib/staff-retreats";

interface MicroclimateWeatherTabProps {
  sanctuarySlug: string;
  onSelectSanctuary?: (slug: string) => void;
}

type TempUnit = "F" | "C";
type DailySlotKey = "morning" | "midday" | "sunset" | "evening";

const PRESET_DATE_WINDOWS: Array<{
  slug: string;
  label: string;
  datesLabel: string;
  startMd: string;
  endMd: string;
  badge: string;
}> = [
    {
      slug: "cozumel",
      label: "Cozumel, Mexico",
      datesLabel: "Apr 1 – Apr 5, 2027",
      startMd: "04-01",
      endMd: "04-05",
      badge: "Next retreat",
    },
    {
      slug: "puerto-vallarta",
      label: "Puerto Vallarta (Marival Harmony / Armony)",
      datesLabel: "Mid-October (dates to be confirmed)",
      startMd: "10-15",
      endMd: "10-18",
      badge: "Fall 2027",
    },
    {
      slug: "nosara",
      label: "Nosara, Costa Rica",
      datesLabel: "Feb 18 – Feb 24, 2027",
      startMd: "02-18",
      endMd: "02-24",
      badge: "Coming Soon",
    },
    {
      slug: "amalfi",
      label: "Amalfi Coast, Italy",
      datesLabel: "May 12 – May 18, 2027",
      startMd: "05-12",
      endMd: "05-18",
      badge: "Coming Soon",
    },
    {
      slug: "bali",
      label: "Ubud & Sidemen, Bali",
      datesLabel: "Sep 15 – Sep 21, 2027",
      startMd: "09-15",
      endMd: "09-21",
      badge: "Coming Soon",
    },
    {
      slug: "riviera-maya",
      label: "Riviera Maya, Mexico",
      datesLabel: "Nov 12 – Nov 16, 2026",
      startMd: "11-12",
      endMd: "11-16",
      badge: "Coming Soon",
    },
  ];

// The words weather_service and sidecar-api use when no live reading was loaded.
const WEATHER_NOT_LIVE = /live weather not loaded/i;

export default function MicroclimateWeatherTab({
  sanctuarySlug,
  onSelectSanctuary,
}: MicroclimateWeatherTabProps) {
  const [activeSlug, setActiveSlug] = useState<string>(sanctuarySlug || "puerto-vallarta");
  const [unit, setUnit] = useState<TempUnit>("F");
  const [weather, setWeather] = useState<WeatherForecast | null>(null);
  const [historical, setHistorical] = useState<HistoricalWeatherResponse | null>(null);
  const [selectedYear, setSelectedYear] = useState<number | "30YR">("30YR");
  const [selectedSlot, setSelectedSlot] = useState<DailySlotKey>("morning");
  const [customStartMd, setCustomStartMd] = useState<string>("10-15");
  const [customEndMd, setCustomEndMd] = useState<string>("10-18");
  const [loading, setLoading] = useState(true);
  const [checkedItems, setCheckedItems] = useState<Record<string, boolean>>({});
  const [customPackInput, setCustomPackInput] = useState("");
  const [extraPackItems, setExtraPackItems] = useState<string[]>([]);
  const [copiedPacking, setCopiedPacking] = useState(false);

  // Sync when parent sanctuarySlug changes
  useEffect(() => {
    if (sanctuarySlug) {
      const normalized = sanctuarySlug.toLowerCase().replace("_", "-");
      setActiveSlug(normalized);
      const preset = PRESET_DATE_WINDOWS.find((p) => normalized.includes(p.slug));
      if (preset) {
        setCustomStartMd(preset.startMd);
        setCustomEndMd(preset.endMd);
      }
    }
  }, [sanctuarySlug]);

  const loadWeatherAndHistory = useCallback(
    async (slugToLoad: string, sMd?: string, eMd?: string, showSpinner: boolean = false) => {
      if (showSpinner) {
        setLoading(true);
      }
      try {
        const [liveData, histData] = await Promise.all([
          fetchSanctuaryWeather(slugToLoad),
          fetchHistoricalWeatherPatterns(slugToLoad, sMd, eMd),
        ]);
        setWeather(liveData);
        setHistorical(histData);
      } catch (e) {
        console.error("Failed to fetch weather & historical patterns:", e);
      } finally {
        setLoading(false);
      }
    },
    []
  );

  useEffect(() => {
    const preset = PRESET_DATE_WINDOWS.find((p) => activeSlug.includes(p.slug));
    const sMd = preset?.startMd || customStartMd;
    const eMd = preset?.endMd || customEndMd;
    loadWeatherAndHistory(activeSlug, sMd, eMd, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeSlug, loadWeatherAndHistory]);

  // Match retreat profile from RETREATS
  const normalizedSlug = activeSlug.toLowerCase().replace("_", "-");
  const matchedRetreat =
    RETREATS.find(
      (r) =>
        r.id.includes(normalizedSlug) ||
        r.slug.includes(normalizedSlug) ||
        normalizedSlug.includes(r.id.split("-")[0])
    ) || RETREATS[0];

  const wp = matchedRetreat.weatherProfile;

  const formatTemp = (tempC: number) => {
    if (unit === "F") {
      return `${Math.round((tempC * 9) / 5 + 32)}°F`;
    }
    return `${Math.round(tempC * 10) / 10}°C`;
  };

  const allPackingItems = [...(wp?.whatToPack || []), ...extraPackItems];
  const checkedCount = allPackingItems.filter((item) => checkedItems[item]).length;

  const togglePackItem = (item: string) => {
    setCheckedItems((prev) => ({ ...prev, [item]: !prev[item] }));
  };

  const handleAddPackItem = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = customPackInput.trim();
    if (!trimmed) return;
    if (!extraPackItems.includes(trimmed)) {
      setExtraPackItems((prev) => [...prev, trimmed]);
      setCheckedItems((prev) => ({ ...prev, [trimmed]: true }));
    }
    setCustomPackInput("");
  };

  const handleCopyPackingGuide = () => {
    if (!wp) return;
    const lines = [
      `KAI WELLNESS RETREATS — WEATHER & PACKING GUIDE`,
      `Retreat: ${matchedRetreat.destination} (${matchedRetreat.locationDetails})`,
      `Dates: ${wp.targetWindow}`,
      `Average high ${wp.avgHighF}°F (${wp.avgHighC}°C) / Low ${wp.avgLowF}°F (${wp.avgLowC}°C) | Sea ${wp.oceanTempF}°F`,
      ``,
      `WHAT TO WEAR:`,
      `• Morning yoga: ${wp.whatToWear.morningPractice}`,
      `• Outings: ${wp.whatToWear.daytimeExcursion}`,
      `• Evenings: ${wp.whatToWear.eveningDining}`,
      ``,
      `WHAT TO PACK CHECKLIST:`,
      ...allPackingItems.map((i) => `[${checkedItems[i] ? "x" : " "}] ${i}`),
    ];
    navigator.clipboard?.writeText(lines.join("\n"));
    setCopiedPacking(true);
    setTimeout(() => setCopiedPacking(false), 2500);
  };

  // Weather and clothes by time of day
  const baseHighC = historical?.climatology_30yr.avg_high_c ?? wp?.avgHighC ?? 27.2;
  const baseLowC = historical?.climatology_30yr.avg_low_c ?? wp?.avgLowC ?? 18.9;
  const baseHumidity = historical?.climatology_30yr.avg_humidity ?? weather?.humidity ?? 64;
  const dailySlots: Record<
    DailySlotKey,
    {
      label: string;
      timeRange: string;
      tempC: number;
      humidity: number;
      uv: string;
      breeze: string;
      whatToWear: string;
      somaticNote: string;
    }
  > = {
    morning: {
      label: "Morning yoga and movement",
      timeRange: "6:30 AM – 9:30 AM",
      tempC: Math.round((baseLowC + 2.2) * 10) / 10,
      humidity: baseHumidity + 6,
      uv: "Low–Moderate (UV 2–4)",
      breeze: "Light wind (about 10 km/h)",
      whatToWear:
        wp?.whatToWear.morningPractice ||
        "Breathable moisture-wicking yoga set with a light organic cotton wrap for early mornings.",
      somaticNote:
        "The coolest part of the day. Best for yoga outside, a run or a swim.",
    },
    midday: {
      label: "Outings during the day",
      timeRange: "11:30 AM – 3:30 PM",
      tempC: baseHighC,
      humidity: baseHumidity,
      uv: `High (UV ${wp?.uvIndex ?? "8"})`,
      breeze: "Sea breeze (about 16 km/h)",
      whatToWear:
        wp?.whatToWear.daytimeExcursion ||
        "UPF 50+ linen overshirt, polarized sunglasses, reef-safe mineral swimwear, and woven walking sandals.",
      somaticNote:
        "Strongest sun of the day. Bring water, a hat and sunscreen on outings.",
    },
    sunset: {
      label: "Sunset sound bath",
      timeRange: "5:00 PM – 6:30 PM",
      tempC: Math.round((baseHighC - 2.8) * 10) / 10,
      humidity: baseHumidity + 2,
      uv: "Low (UV 1–2)",
      breeze: "Cooler, light wind (11 km/h)",
      whatToWear:
        "Relaxed linen lounge set with a soft cashmere or woven cotton shawl for when it cools down.",
      somaticNote:
        "You lie still for a while, so bring something warm.",
    },
    evening: {
      label: "Dinner outside",
      timeRange: "7:30 PM – 10:00 PM",
      tempC: Math.round((baseLowC + 1.0) * 10) / 10,
      humidity: baseHumidity + 4,
      uv: "None, after dark",
      breeze: "Light wind (about 9 km/h)",
      whatToWear:
        wp?.whatToWear.eveningDining ||
        "Linen trousers or maxi dress with a light knit layer for open-air coastal dining.",
      somaticNote:
        "It cools down after dark. A light layer is enough.",
    },
  };

  const activeSlot = dailySlots[selectedSlot];
  // Years without measurements are filled in from averages, so they are not offered as past weather.
  const measuredYears = historical?.historical_years.filter((y) => !y.estimated) ?? [];
  const activeYearRecord =
    selectedYear === "30YR"
      ? historical?.historical_years?.[0]
      : historical?.historical_years?.find((y) => y.year === selectedYear) ||
      historical?.historical_years?.[0];

  return (
    <div className="space-y-6">
      {/* 1. Top Interactive Bar: Destination / Date Presets + °F/°C Toggle + Refresh */}
      <div className="bg-white p-5 rounded-2xl border border-[#E5DDD0] shadow-sm space-y-4">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div>
            <div className="flex items-center space-x-2">
              <span className="p-1.5 rounded-md bg-amber-500/10 text-amber-700">
                <Sun className="w-4 h-4" />
              </span>
              <h2 className="font-serif text-lg font-bold text-[#2D3E35]">
                Typical weather and what to pack
              </h2>
            </div>
            <p className="text-xs text-[#5C6B5E] mt-1">
              Usual weather for the retreat dates, from Open-Meteo and 30-year averages.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {/* °F / °C Interactive Unit Toggle */}
            <div className="inline-flex rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] p-0.5">
              <button
                type="button"
                onClick={() => setUnit("F")}
                className={`px-3 py-1 text-xs font-bold rounded-md transition-all ${unit === "F"
                    ? "bg-[#2D3E35] text-[#FAF7F2] shadow-2xs"
                    : "text-[#5C6B5E] hover:text-[#2D3E35]"
                  }`}
              >
                °F (Fahrenheit)
              </button>
              <button
                type="button"
                onClick={() => setUnit("C")}
                className={`px-3 py-1 text-xs font-bold rounded-md transition-all ${unit === "C"
                    ? "bg-[#2D3E35] text-[#FAF7F2] shadow-2xs"
                    : "text-[#5C6B5E] hover:text-[#2D3E35]"
                  }`}
              >
                °C (Celsius)
              </button>
            </div>

            <button
              type="button"
              onClick={() => loadWeatherAndHistory(activeSlug, customStartMd, customEndMd, true)}
              disabled={loading}
              className="inline-flex items-center space-x-1.5 px-3 py-1.5 text-xs font-semibold text-[#2D3E35] bg-[#F2ECE4] hover:bg-[#EBE3D8] border border-[#E5DDD0] rounded-lg transition-all shadow-2xs"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
              <span>Refresh</span>
            </button>
          </div>
        </div>

        {/* Quick Destination & Target Retreat Date Selector Pills */}
        <div className="pt-2 border-t border-[#E5DDD0]">
          <div className="text-[11px] font-bold uppercase tracking-wider text-[#5C6B5E] mb-2 flex items-center gap-1.5">
            <Compass className="w-3.5 h-3.5 text-[#C07D63]" />
            <span>Retreat and dates:</span>
          </div>
          <div className="flex flex-wrap gap-2">
            {PRESET_DATE_WINDOWS.filter((preset) => STAFF_PLACES.some((place) => place.slug === preset.slug)).map((preset) => {
              const isSelected = activeSlug.includes(preset.slug);
              return (
                <button
                  key={preset.slug}
                  type="button"
                  onClick={() => {
                    setActiveSlug(preset.slug);
                    setCustomStartMd(preset.startMd);
                    setCustomEndMd(preset.endMd);
                    onSelectSanctuary?.(preset.slug);
                  }}
                  className={`px-3.5 py-2 rounded-xl text-left transition-all border flex items-center gap-2.5 ${isSelected
                      ? "bg-[#2D3E35] text-[#FAF7F2] border-[#2D3E35] shadow-sm"
                      : "bg-[#FAF7F2] text-[#2D3E35] border-[#E5DDD0] hover:bg-[#F2ECE4]"
                    }`}
                >
                  <div>
                    <div className="text-xs font-bold flex items-center gap-1.5">
                      <span>{preset.label}</span>
                      {preset.slug === "puerto-vallarta" && (
                        <span className="text-[9px] uppercase tracking-wider px-1.5 py-0.5 rounded bg-[#C07D63] text-white font-bold">
                          Fall 2027
                        </span>
                      )}
                    </div>
                    <div
                      className={`text-[10px] ${isSelected ? "text-[#FAF7F2]/80" : "text-[#5C6B5E]"
                        }`}
                    >
                      Dates: {preset.datesLabel}
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
        </div>

        {/* Custom Potential Dates Explorer Bar */}
        <div className="p-3.5 rounded-xl bg-[#FAF7F2] border border-[#E5DDD0] flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-xs text-[#2D3E35]">
            <Calendar className="w-4 h-4 text-[#C07D63] shrink-0" />
            <span>
              <strong>Check other dates:</strong> type a month and day (for example{" "}
              <code className="px-1 py-0.5 bg-white rounded border border-[#E5DDD0]">10-15</code> to{" "}
              <code className="px-1 py-0.5 bg-white rounded border border-[#E5DDD0]">10-18</code>) to see the usual weather and recent years:
            </span>
          </div>
          <div className="flex items-center gap-2">
            <input
              type="text"
              value={customStartMd}
              onChange={(e) => setCustomStartMd(e.target.value)}
              placeholder="MM-DD (10-15)"
              aria-label="Start Month-Day (MM-DD)"
              className="w-24 px-2.5 py-1.5 text-xs font-mono bg-white border border-[#E5DDD0] rounded-lg text-[#2D3E35]"
            />
            <span className="text-xs text-[#5C6B5E]">to</span>
            <input
              type="text"
              value={customEndMd}
              onChange={(e) => setCustomEndMd(e.target.value)}
              placeholder="MM-DD (10-18)"
              aria-label="End Month-Day (MM-DD)"
              className="w-24 px-2.5 py-1.5 text-xs font-mono bg-white border border-[#E5DDD0] rounded-lg text-[#2D3E35]"
            />
            <button
              type="button"
              onClick={() => loadWeatherAndHistory(activeSlug, customStartMd, customEndMd, true)}
              className="px-3 py-1.5 text-xs font-bold rounded-lg bg-[#C07D63] text-white hover:bg-[#a86a52] transition-colors"
            >
              Check Dates
            </button>
          </div>
        </div>
      </div>

      {/* 2. Weather now and usual weather for the dates */}
      {weather && (
        <div className="p-6 rounded-2xl bg-gradient-to-br from-[#FAF7F2] via-white to-[#F2ECE4] border border-[#E5DDD0] shadow-sm space-y-6">
          <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 border-b border-[#E5DDD0] pb-5">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs font-bold text-[#C07D63] uppercase tracking-wider">
                  {matchedRetreat.destination}
                </span>
                <span className="text-[10px] font-semibold px-2.5 py-0.5 bg-emerald-50 text-emerald-800 border border-emerald-200 rounded-full flex items-center gap-1">
                  <CheckCircle2 className="w-3 h-3 text-emerald-600" />
                  <span>{WEATHER_NOT_LIVE.test(weather.conditions) ? "Usual weather for the season" : "Weather from Open-Meteo"}</span>
                </span>
              </div>
              <h3 className="font-serif text-2xl font-bold text-[#2D3E35] mt-1">
                {weather.location_name}
              </h3>
              <div className="text-sm text-[#5C6B5E] mt-0.5 flex items-center space-x-2">
                <CloudSun className="w-4 h-4 text-amber-600" />
                <span>
                  Now: {weather.conditions} • Retreat dates:{" "}
                  <strong className="text-[#2D3E35]">{wp?.targetWindow || matchedRetreat.dates}</strong>
                </span>
              </div>
            </div>

            <div className="flex items-center gap-5">
              <div className="text-right">
                <div className="text-[10px] uppercase tracking-wider font-bold text-[#5C6B5E]">
                  {WEATHER_NOT_LIVE.test(weather.conditions) ? "Usual for the season" : "Right now"}
                </div>
                <div className="text-4xl font-serif font-bold text-[#2D3E35]">
                  {formatTemp(weather.current_temp_c)}
                </div>
                <div className="text-[11px] text-[#5C6B5E]">
                  Feels like {formatTemp(weather.feels_like_c)}
                </div>
              </div>

              {wp && (
                <div className="pl-5 border-l border-[#E5DDD0] text-right">
                  <div className="text-[10px] uppercase tracking-wider font-bold text-[#C07D63]">
                    Historical Retreat Avg
                  </div>
                  <div className="text-3xl font-serif font-bold text-[#2D3E35]">
                    {unit === "F"
                      ? `${wp.avgHighF}°F / ${wp.avgLowF}°F`
                      : `${wp.avgHighC}°C / ${wp.avgLowC}°C`}
                  </div>
                  <div className="text-[11px] text-[#5C6B5E]">
                    Ocean: {unit === "F" ? `${wp.oceanTempF}°F` : `${wp.oceanTempC}°C`} •{" "}
                    {wp.rainDays}
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* 4 Key Climate Metric Cards */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            <div className="p-3.5 rounded-xl bg-white border border-[#E5DDD0] shadow-2xs">
              <div className="flex items-center justify-between text-[#5C6B5E]">
                <span className="text-xs font-medium">Humidity</span>
                <Droplets className="w-4 h-4 text-sky-600" />
              </div>
              <div className="mt-2 text-xl font-serif font-bold text-[#2D3E35]">
                {baseHumidity}%
              </div>
              <div className="text-[11px] text-[#5C6B5E] mt-0.5">
                Now: {weather.humidity}%
              </div>
            </div>

            <div className="p-3.5 rounded-xl bg-white border border-[#E5DDD0] shadow-2xs">
              <div className="flex items-center justify-between text-[#5C6B5E]">
                <span className="text-xs font-medium">Sea temperature</span>
                <Waves className="w-4 h-4 text-teal-600" />
              </div>
              <div className="mt-2 text-xl font-serif font-bold text-[#2D3E35]">
                {wp
                  ? unit === "F"
                    ? `${wp.oceanTempF}°F`
                    : `${wp.oceanTempC}°C`
                  : formatTemp(24.4)}
              </div>
              <div className="text-[11px] text-teal-800 font-medium mt-0.5">
                Usual for these dates
              </div>
            </div>

            <div className="p-3.5 rounded-xl bg-white border border-[#E5DDD0] shadow-2xs">
              <div className="flex items-center justify-between text-[#5C6B5E]">
                <span className="text-xs font-medium">Sun strength (UV)</span>
                <Sun className="w-4 h-4 text-amber-600" />
              </div>
              <div className="mt-2 text-xl font-serif font-bold text-[#2D3E35]">
                UV {weather.uv_index}
              </div>
              <div className="text-[11px] text-amber-800 font-medium mt-0.5">
                6 and above needs sunscreen
              </div>
            </div>

            <div className="p-3.5 rounded-xl bg-white border border-[#E5DDD0] shadow-2xs">
              <div className="flex items-center justify-between text-[#5C6B5E]">
                <span className="text-xs font-medium">Wind</span>
                <Wind className="w-4 h-4 text-emerald-600" />
              </div>
              <div className="mt-2 text-xl font-serif font-bold text-[#2D3E35]">
                {weather.wind_speed_kmh} <span className="text-xs font-normal">km/h</span>
              </div>
              <div className="text-[11px] text-[#5C6B5E] mt-0.5">Usually stronger in the afternoon</div>
            </div>
          </div>

          {/* 3. INTERACTIVE MULTI-YEAR HISTORICAL WEATHER EXPLORER */}
          {historical && (
            <div className="p-5 rounded-2xl bg-white border border-[#E5DDD0] space-y-4">
              <div className="flex flex-col md:flex-row md:items-center justify-between gap-3 border-b border-[#E5DDD0] pb-3">
                <div>
                  <span className="text-[10px] font-bold uppercase tracking-wider text-[#C07D63]">
                    Weather on these dates ({historical.start_md} to{" "}
                    {historical.end_md})
                  </span>
                  <h4 className="font-serif text-base font-bold text-[#2D3E35]">
                    {measuredYears.length > 0 ? "Measured weather next to the usual average" : "Usual average (past years could not be loaded)"}
                  </h4>
                </div>

                {/* Year Selector Pills */}
                <div className="flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    onClick={() => setSelectedYear("30YR")}
                    className={`px-3 py-1 rounded-lg text-xs font-bold transition-all ${selectedYear === "30YR"
                        ? "bg-[#2D3E35] text-[#FAF7F2]"
                        : "bg-[#FAF7F2] text-[#5C6B5E] hover:text-[#2D3E35] border border-[#E5DDD0]"
                      }`}
                  >
                    Usual
                  </button>
                  {measuredYears.map((yr) => (
                    <button
                      key={yr.year}
                      type="button"
                      onClick={() => setSelectedYear(yr.year)}
                      className={`px-3 py-1 rounded-lg text-xs font-bold transition-all ${selectedYear === yr.year
                          ? "bg-[#C07D63] text-white shadow-2xs"
                          : "bg-[#FAF7F2] text-[#5C6B5E] hover:text-[#2D3E35] border border-[#E5DDD0]"
                        }`}
                    >
                      {yr.year}
                    </button>
                  ))}
                </div>
              </div>

              {/* Multi-Year Summary Comparison Bar */}
              <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5">
                {measuredYears.map((yr) => {
                  const isFocused = selectedYear === yr.year;
                  return (
                    <button
                      key={yr.year}
                      type="button"
                      onClick={() => setSelectedYear(yr.year)}
                      className={`p-3 rounded-xl border text-left transition-all ${isFocused
                          ? "bg-[#FAF7F2] border-[#C07D63] ring-1 ring-[#C07D63]"
                          : "bg-[#FAF7F2]/60 border-[#E5DDD0] hover:bg-[#FAF7F2]"
                        }`}
                    >
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-bold text-[#2D3E35]">{yr.year}</span>
                        <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/10 text-amber-800 font-semibold">
                          {yr.total_precip_mm === 0 ? "100% Dry" : `${yr.total_precip_mm}mm`}
                        </span>
                      </div>
                      <div className="mt-1.5 text-sm font-serif font-bold text-[#2D3E35]">
                        {unit === "F"
                          ? `${Math.round(yr.avg_high_f)}° / ${Math.round(yr.avg_low_f)}°F`
                          : `${yr.avg_high_c}° / ${yr.avg_low_c}°C`}
                      </div>
                      <div className="text-[10px] text-[#5C6B5E] mt-0.5">
                        Wind: {yr.avg_wind_kmh} km/h
                      </div>
                    </button>
                  );
                })}
              </div>

              {/* Day-by-Day Breakdown for Selected Year / Baseline */}
              {activeYearRecord && (
                <div className="space-y-2.5 pt-2">
                  <div className="flex items-center justify-between text-xs text-[#5C6B5E]">
                    <span>
                      Day by day (
                      <strong className="text-[#2D3E35]">
                        {selectedYear === "30YR"
                          ? "usual weather, approximate"
                          : `weather in ${activeYearRecord.year}`}
                      </strong>
                      ):
                    </span>
                    <span className="text-[11px] font-medium text-[#C07D63]">
                      {historical.climate_model}
                    </span>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                    {activeYearRecord.days.map((day, idx) => {
                      const barWidthPct = Math.min(
                        100,
                        Math.max(35, Math.round(((day.high_c - 12) / 24) * 100))
                      );
                      return (
                        <div
                          key={day.date}
                          className="p-3.5 rounded-xl bg-[#FAF7F2] border border-[#E5DDD0] space-y-2"
                        >
                          <div className="flex items-center justify-between">
                            <span className="text-xs font-bold text-[#2D3E35]">
                              Day {idx + 1} ({day.date.slice(5)})
                            </span>
                            <Sun className="w-4 h-4 text-amber-500" />
                          </div>
                          <div className="flex items-baseline justify-between">
                            <span className="text-lg font-serif font-bold text-[#2D3E35]">
                              {unit === "F" ? `${Math.round(day.high_f)}°F` : `${day.high_c}°C`}{" "}
                              <span className="text-xs font-normal text-[#5C6B5E]">High</span>
                            </span>
                            <span className="text-xs font-medium text-[#5C6B5E]">
                              {unit === "F" ? `${Math.round(day.low_f)}°F` : `${day.low_c}°C`} Low
                            </span>
                          </div>
                          {/* Visual Temperature Range Bar */}
                          <div className="w-full h-2 rounded-full bg-[#E5DDD0] overflow-hidden">
                            <div
                              className="h-full rounded-full bg-gradient-to-r from-emerald-500 via-amber-400 to-[#C07D63]"
                              style={{ width: `${barWidthPct}%` }}
                            />
                          </div>
                          <div className="text-[11px] text-[#5C6B5E] flex items-center justify-between">
                            <span>Rain: {day.precip_mm}mm</span>
                            <span>UV: {day.uv_index}</span>
                            <span>Wind: {day.wind_kmh}km/h</span>
                          </div>
                          <div className="text-[11px] text-[#2D3E35] font-medium truncate">
                            {day.condition}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Regional Historical Pattern & Model Notes */}
              {wp && (
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs pt-2">
                  <div className="p-3.5 rounded-lg bg-[#FAF7F2] border border-[#E5DDD0] space-y-1">
                    <strong className="text-[#2D3E35] block">
                      Usual weather:
                    </strong>
                    <p className="text-[#5C6B5E] leading-relaxed">{wp.climateSummary}</p>
                  </div>
                  <div className="p-3.5 rounded-lg bg-[#FAF7F2] border border-[#E5DDD0] space-y-1">
                    <strong className="text-[#2D3E35] block">What to expect:</strong>
                    <p className="text-[#5C6B5E] leading-relaxed">{wp.historicalPattern}</p>
                  </div>
                  <div className="p-3.5 rounded-lg bg-[#FAF7F2] border border-[#E5DDD0] space-y-1">
                    <strong className="text-[#2D3E35] block">About these numbers:</strong>
                    <p className="text-[#5C6B5E] leading-relaxed">{wp.weatherModelNote}</p>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* 4. What to wear by time of day */}
          <div className="p-5 rounded-2xl bg-white border border-[#E5DDD0] space-y-4">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-[#E5DDD0] pb-3">
              <div>
                <span className="text-[10px] font-bold uppercase tracking-wider text-[#C07D63]">
                  By time of day
                </span>
                <h4 className="font-serif text-base font-bold text-[#2D3E35] flex items-center gap-2">
                  <Shirt className="w-4 h-4 text-[#C07D63]" />
                  <span>Pick a time to see the weather and what to wear</span>
                </h4>
              </div>
              <span className="text-xs text-[#5C6B5E]">
                For {matchedRetreat.destination}
              </span>
            </div>

            {/* 4 Interactive Time-of-Day Buttons */}
            <div className="grid grid-cols-2 lg:grid-cols-4 gap-2.5">
              {(Object.keys(dailySlots) as DailySlotKey[]).map((slotKey) => {
                const slot = dailySlots[slotKey];
                const isSelected = selectedSlot === slotKey;
                return (
                  <button
                    key={slotKey}
                    type="button"
                    onClick={() => setSelectedSlot(slotKey)}
                    className={`p-3.5 rounded-xl border text-left transition-all ${isSelected
                        ? "bg-[#2D3E35] text-[#FAF7F2] border-[#2D3E35] shadow-sm"
                        : "bg-[#FAF7F2] text-[#2D3E35] border-[#E5DDD0] hover:bg-[#F2ECE4]"
                      }`}
                  >
                    <div className="text-[10px] font-bold uppercase tracking-wider opacity-80">
                      {slot.timeRange}
                    </div>
                    <div className="text-xs font-bold mt-0.5">{slot.label}</div>
                    <div className="mt-2 text-lg font-serif font-bold">
                      {formatTemp(slot.tempC)}
                    </div>
                  </button>
                );
              })}
            </div>

            {/* Selected Time Slot Detail Panel */}
            <div className="p-4 rounded-xl bg-[#FAF7F2] border border-[#E5DDD0] grid grid-cols-1 lg:grid-cols-3 gap-4 text-xs">
              <div className="space-y-1.5">
                <div className="font-bold text-[#2D3E35] flex items-center gap-1.5">
                  <Thermometer className="w-4 h-4 text-[#C07D63]" />
                  <span>
                    {activeSlot.label} ({activeSlot.timeRange})
                  </span>
                </div>
                <div className="text-[#5C6B5E] space-y-1">
                  <p>
                    <strong className="text-[#2D3E35]">Temperature:</strong>{" "}
                    {formatTemp(activeSlot.tempC)} • Humidity: {activeSlot.humidity}%
                  </p>
                  <p>
                    <strong className="text-[#2D3E35]">Sun:</strong> {activeSlot.uv}
                  </p>
                  <p>
                    <strong className="text-[#2D3E35]">Wind:</strong> {activeSlot.breeze}
                  </p>
                </div>
              </div>

              <div className="space-y-1.5">
                <div className="font-bold text-[#2D3E35] flex items-center gap-1.5">
                  <Shirt className="w-4 h-4 text-[#C07D63]" />
                  <span>What to wear</span>
                </div>
                <p className="text-[#2D3E35] leading-relaxed bg-white p-3 rounded-lg border border-[#E5DDD0]">
                  {activeSlot.whatToWear}
                </p>
              </div>

              <div className="space-y-1.5">
                <div className="font-bold text-[#2D3E35] flex items-center gap-1.5">
                  <HeartPulse className="w-4 h-4 text-[#C07D63]" />
                  <span>Tip</span>
                </div>
                <p className="text-[#5C6B5E] leading-relaxed bg-white p-3 rounded-lg border border-[#E5DDD0]">
                  {activeSlot.somaticNote}
                </p>
              </div>
            </div>
          </div>

          {/* 5. INTERACTIVE "WHAT TO PACK" CHECKLIST */}
          {wp && (
            <div className="p-5 rounded-2xl bg-white border border-[#E5DDD0] space-y-4">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-[#E5DDD0] pb-3">
                <div>
                  <div className="font-serif text-base font-bold text-[#2D3E35] flex items-center gap-2">
                    <Briefcase className="w-4 h-4 text-[#C07D63]" />
                    <span>Interactive &ldquo;What to Pack&rdquo; Checklist ({matchedRetreat.destination})</span>
                  </div>
                  <p className="text-xs text-[#5C6B5E] mt-0.5">
                    Click items to check them off as you prepare, add custom items, or copy the full climate &amp; packing guide.
                  </p>
                </div>

                <div className="flex items-center gap-2">
                  <span className="text-xs font-bold text-[#2D3E35] bg-[#FAF7F2] px-3 py-1.5 rounded-lg border border-[#E5DDD0]">
                    {checkedCount} / {allPackingItems.length} Packed
                  </span>
                  <button
                    type="button"
                    onClick={handleCopyPackingGuide}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-bold rounded-lg bg-[#2D3E35] text-[#FAF7F2] hover:bg-[#1f2c25] transition-colors"
                  >
                    {copiedPacking ? (
                      <>
                        <Check className="w-3.5 h-3.5 text-emerald-300" />
                        <span>Copied Guide!</span>
                      </>
                    ) : (
                      <>
                        <Copy className="w-3.5 h-3.5" />
                        <span>Copy Packing Guide</span>
                      </>
                    )}
                  </button>
                </div>
              </div>

              {/* Checklist Grid */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                {allPackingItems.map((item, idx) => {
                  const isChecked = !!checkedItems[item];
                  return (
                    <button
                      key={`${item}-${idx}`}
                      type="button"
                      onClick={() => togglePackItem(item)}
                      className={`p-3 rounded-xl border text-left text-xs flex items-start gap-2.5 transition-all ${isChecked
                          ? "bg-emerald-50/70 border-emerald-300 text-[#2D3E35] line-through opacity-80"
                          : "bg-[#FAF7F2] border-[#E5DDD0] text-[#2D3E35] hover:bg-[#F2ECE4]"
                        }`}
                    >
                      <CheckCircle2
                        className={`w-4 h-4 shrink-0 mt-0.5 ${isChecked ? "text-emerald-600" : "text-[#C07D63]"
                          }`}
                      />
                      <span>{item}</span>
                    </button>
                  );
                })}
              </div>

              {/* Add Custom Packing Item */}
              <form onSubmit={handleAddPackItem} className="flex items-center gap-2 pt-1">
                <input
                  type="text"
                  value={customPackInput}
                  onChange={(e) => setCustomPackInput(e.target.value)}
                  placeholder="Add something to pack"
                  className="flex-1 px-3 py-2 text-xs bg-[#FAF7F2] border border-[#E5DDD0] rounded-xl text-[#2D3E35]"
                />
                <button
                  type="submit"
                  className="inline-flex items-center gap-1 px-3.5 py-2 text-xs font-bold rounded-xl bg-[#F2ECE4] hover:bg-[#E5DDD0] text-[#2D3E35] transition-colors"
                >
                  <Plus className="w-3.5 h-3.5" />
                  <span>Add Item</span>
                </button>
              </form>
            </div>
          )}

          {/* Best times outdoors */}
          <div className="space-y-3 pt-1">
            <h4 className="font-serif text-sm font-bold text-[#2D3E35] flex items-center space-x-2">
              <ShieldCheck className="w-4 h-4 text-[#C07D63]" />
              <span>Best times outdoors</span>
            </h4>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
              <div className="p-4 rounded-xl bg-white border border-[#E5DDD0] space-y-1.5">
                <div className="font-semibold text-[#2D3E35] flex items-center space-x-1.5">
                  <Clock className="w-3.5 h-3.5 text-sky-700" />
                  <span>Morning yoga</span>
                </div>
                <p className="text-[#5C6B5E] leading-relaxed">
                  {weather.prana_breathwork_window}
                </p>
              </div>

              <div className="p-4 rounded-xl bg-white border border-[#E5DDD0] space-y-1.5">
                <div className="font-semibold text-[#2D3E35] flex items-center space-x-1.5">
                  <Clock className="w-3.5 h-3.5 text-amber-700" />
                  <span>Sunset sound bath</span>
                </div>
                <p className="text-[#5C6B5E] leading-relaxed">
                  {weather.sunset_sound_bath_recommendation}
                </p>
              </div>
            </div>

            <div className="p-4 rounded-xl bg-[#FAF7F2] border border-[#E5DDD0] flex items-start space-x-3 text-xs">
              <Sparkles className="w-5 h-5 text-[#C07D63] shrink-0 mt-0.5" />
              <div className="space-y-1">
                <span className="font-bold text-[#2D3E35]">
                  Advice for this weather:
                </span>
                <p className="text-[#2D3E35] leading-relaxed">
                  {weather.nurse_somatic_guidance}
                </p>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
