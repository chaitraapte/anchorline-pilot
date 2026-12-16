import ScrollGradientReveal from "@/components/ui/scroll-gradient-reveal"

const DASHBOARD = "https://anchorline-pilot-roan.vercel.app"

export default function Home() {
  return (
    <main className="bg-[#0B2447] text-white">
      <ScrollGradientReveal
        label="Anchorline Capital introduction"
        beforeColor="#F4F6F9"
        gradient={["#E3EBF8", "#9DB8E8", "#3F6FD0", "#16397A"]}
        afterColor="#0B2447"
        beforeText="Anchorline Capital"
        beforeText2="Scroll to see the pilot"
        beforeTextColor="#0F1B2D"
        beforeTextColor2="rgba(15, 27, 45, 0.5)"
        afterText="News in. Trades out."
        afterText2="Every decision explained."
        afterTextColor="#F4F6F9"
        afterTextColor2="rgba(244, 246, 249, 0.6)"
        letterSpacing="-0.04em"
      />
      <section className="mx-auto flex max-w-2xl flex-col items-center gap-6 px-6 py-24 text-center">
        <p className="text-lg text-white/80">
          An autonomous AI system reads company news and SEC filings, trades a $100,000 Alpaca{" "}
          <strong>paper</strong> portfolio within hard risk limits, and reports every trade with its source.
          Paper money only. Not investment advice.
        </p>
        <a
          href={DASHBOARD}
          className="rounded-full bg-white px-8 py-3 text-sm font-semibold text-[#0B2447] transition hover:bg-white/90"
        >
          Open the dashboards
        </a>
      </section>
    </main>
  )
}
