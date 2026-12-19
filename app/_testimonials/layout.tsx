import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Past Retreat Photos",
  description:
    "Photos from past KAI Wellness Retreats sanctuaries.",
  alternates: {
    canonical: "https://kaiwellnessretreats.com/testimonials",
  },
  openGraph: {
    title: "Past Retreat Photos | KAI Wellness Retreats",
    description:
      "Photos from past KAI Wellness Retreats sanctuaries.",
    url: "https://kaiwellnessretreats.com/testimonials",
    siteName: "KAI Wellness Retreats",
    images: [
      {
        url: "https://images.unsplash.com/photo-1512813195386-6cf811ad3542?auto=format&fit=crop&w=1200&q=80",
        width: 1200,
        height: 630,
        alt: "KAI Wellness Retreats — Past Retreat Photos",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: "Past Retreat Photos | KAI Wellness Retreats",
    description:
      "Photos from past KAI Wellness Retreats sanctuaries.",
    images: [
      "https://images.unsplash.com/photo-1512813195386-6cf811ad3542?auto=format&fit=crop&w=1200&q=80",
    ],
  },
};

export default function TestimonialsLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const breadcrumbJsonLd = {
    "@context": "https://schema.org",
    "@type": "BreadcrumbList",
    itemListElement: [
      {
        "@type": "ListItem",
        position: 1,
        name: "Home",
        item: "https://kaiwellnessretreats.com",
      },
      {
        "@type": "ListItem",
        position: 2,
        name: "Past Retreat Photos",
        item: "https://kaiwellnessretreats.com/testimonials",
      },
    ],
  };

  return (
    <>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(breadcrumbJsonLd).replace(/</g, "\\u003c") }}
      />
      {children}
    </>
  );
}

