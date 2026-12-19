"use client";

import Link from "next/link";
import Image from "next/image";
import { Camera, ArrowRight } from "lucide-react";

interface PastPhotoItem {
  id: string;
  imageUrl: string;
  title: string;
  location: string;
  date: string;
  category: "somatic" | "cultural" | "endurance" | "culinary";
  caption: string;
}


const PAST_PHOTOS: PastPhotoItem[] = [
  {
    id: "photo-1",
    imageUrl: "https://images.unsplash.com/photo-1512813195386-6cf811ad3542?auto=format&fit=crop&w=1200&q=85",
    title: "Sunrise Oceanfront Somatic Flow",
    location: "Banderas Bay / Puerto Vallarta Scouting & Coastal Sanctuary",
    date: "Winter Season",
    category: "somatic",
    caption: "Morning anatomical vinyasa and vagal breathwork as the Pacific sun rises over the Sierra Madre foothills.",
  },
  {
    id: "photo-2",
    imageUrl: "https://images.unsplash.com/photo-1506126613408-eca07ce68773?auto=format&fit=crop&w=1200&q=85",
    title: "432Hz Crystal Singing Bowl Sound Bath",
    location: "Riviera Maya Ocean Terrace",
    date: "Autumn Cohort",
    category: "somatic",
    caption: "Kareena Islam leading a 75-minute crystal singing bowl session at twilight.",
  },
  {
    id: "photo-3",
    imageUrl: "https://images.unsplash.com/photo-1540555700478-4be289fbecef?auto=format&fit=crop&w=1200&q=85",
    title: "Melange Thermal Hydrotherapy & Myofascial Reset",
    location: "Marival Harmony (Armony) Sanctuary",
    date: "Founder Preview",
    category: "endurance",
    caption: "Contrast saltwater hydrotherapy and psoas decompression co-designed with Ironman athlete Armaan Islam.",
  },
  {
    id: "photo-4",
    imageUrl: "https://images.unsplash.com/photo-1518548419970-58e3b4079ab2?auto=format&fit=crop&w=1200&q=85",
    title: "Indigenous Artisan & Cacao Cultural Circle",
    location: "Jalisco & Yucatán Cultural Integration",
    date: "Past Sanctuary",
    category: "cultural",
    caption: "Where your peace within blends with the pieces around — honoring local Wixárika and Mayan ceremonial traditions.",
  },
  {
    id: "photo-5",
    imageUrl: "https://images.unsplash.com/photo-1507525428034-b723cf961d3e?auto=format&fit=crop&w=1200&q=85",
    title: "Coastal Endurance Mobility & Breath Pacing",
    location: "Pacific Shoreline",
    date: "Morning Session",
    category: "endurance",
    caption: "Armaan & Kareena leading nasal cadence breathing and active Zone-2 coastal recovery walks.",
  },
  {
    id: "photo-6",
    imageUrl: "https://images.unsplash.com/photo-1533105079780-92b9be482077?auto=format&fit=crop&w=1200&q=85",
    title: "Anti-Inflammatory Sea-to-Table Harvest Banquet",
    location: "Candlelit Sanctuary Terrace",
    date: "Farewell Evening",
    category: "culinary",
    caption: "Chef-prepared anti-inflammatory coastal cuisine paired with zero-proof hibiscus, ginger, and mineral botanical elixirs.",
  },
];

export default function TestimonialsPage() {
  return (
    <div className="py-12 sm:py-20 px-4 sm:px-6 lg:px-8 max-w-7xl mx-auto space-y-20">
      <section className="text-center max-w-4xl mx-auto space-y-6">
        <span className="inline-flex items-center gap-2 rounded-full bg-sand px-4 py-1.5 text-xs uppercase tracking-[0.22em] text-olive font-semibold border border-sand-border">
          <Camera className="h-3.5 w-3.5 text-terracotta" />
          <span>Past Retreat Photos</span>
        </span>

        <h1 className="font-serif text-4xl sm:text-6xl text-sage font-light tracking-tight leading-tight">
          Retreat Photos
        </h1>

        <p className="text-sm sm:text-base text-sage/80 font-light leading-relaxed max-w-3xl mx-auto">
          A look back at past KAI sanctuaries with <strong>Kareena Islam</strong> &amp; <strong>Armaan Islam</strong>.
        </p>
      </section>

      {/* 2. PAST RETREAT PHOTO GALLERY */}
      <section className="space-y-8">
        <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4 border-b border-sand-border pb-5">
          <div>
            <span className="text-xs uppercase tracking-[0.25em] text-terracotta font-semibold">
              Visual Memories
            </span>
            <h2 className="font-serif text-3xl sm:text-4xl text-sage font-light mt-1">
              Past Retreat Photo Gallery &amp; Marival Harmony Previews
            </h2>
          </div>
          <span className="text-xs text-sage/70">
            Captured across coastal Mexico, Banderas Bay &amp; KAI Somatic Circles
          </span>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
          {PAST_PHOTOS.map((photo) => (
            <div
              key={photo.id}
              className="group rounded-3xl overflow-hidden border border-sand-border bg-linen shadow-sm hover:shadow-md transition-all flex flex-col justify-between"
            >
              <div className="relative h-64 w-full overflow-hidden bg-sand">
                <Image
                  src={photo.imageUrl}
                  alt={photo.title}
                  fill
                  sizes="(max-width: 768px) 100vw, (max-width: 1200px) 50vw, 33vw"
                  className="object-cover transition-transform duration-700 group-hover:scale-105"
                />
                <div className="absolute inset-0 bg-gradient-to-t from-sage-dark/85 via-transparent to-transparent" />
                <div className="absolute top-3 left-3 right-3 flex items-center justify-between">
                  <span className="rounded-full bg-linen/90 px-3 py-1 text-[10px] font-semibold uppercase tracking-wider text-sage">
                    {photo.location}
                  </span>
                  <span className="rounded-full bg-terracotta/90 px-2.5 py-0.5 text-[10px] font-medium uppercase tracking-wider text-linen">
                    {photo.category}
                  </span>
                </div>
                <div className="absolute bottom-3 left-4 right-4 text-linen">
                  <h3 className="font-serif text-xl font-normal">{photo.title}</h3>
                </div>
              </div>
              <div className="p-5">
                <p className="text-xs text-sage/80 leading-relaxed">{photo.caption}</p>
              </div>
            </div>
          ))}
        </div>
      </section>

      <section className="text-center">
        <Link
          href="/book"
          className="inline-flex items-center gap-2 rounded-full bg-sage px-8 py-4 text-xs uppercase tracking-[0.2em] font-medium text-linen hover:bg-sage-dark transition-all shadow-md"
        >
          <span>Reserve the Next Retreat</span>
          <ArrowRight className="h-4 w-4" />
        </Link>
      </section>
    </div>
  );
}
