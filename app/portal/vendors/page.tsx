import React from "react";
import VendorSuppliersRegistry from "@/components/portal/VendorSuppliersRegistry";

export const metadata = {
  title: "Vendors | KAI staff portal",
  description: "Hotels, drivers and other suppliers for KAI Wellness Retreats."
};

export default function VendorsPage() {
  return (
    <div className="max-w-7xl mx-auto space-y-6">
      <VendorSuppliersRegistry />
    </div>
  );
}
