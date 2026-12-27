import React from "react";
import TravelLogisticsMapView from "@/components/portal/TravelLogisticsMapView";

export const metadata = {
  title: "Destinations | KAI staff portal",
  description: "Routes, weather, restaurants and guest reviews for each retreat."
};

export default function TravelLogisticsPage() {
  return (
    <div className="max-w-7xl mx-auto space-y-6">
      <TravelLogisticsMapView />
    </div>
  );
}
