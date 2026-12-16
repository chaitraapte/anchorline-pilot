import ScrollGradientReveal from "@/components/ui/scroll-gradient-reveal"

const settings = {
  beforeColor: "#F7F3F0",
  afterColor: "#120A07",
  scrollLength: 3,
  waveHeight: 0.6,
  waveWidth: 0.25,
  wavePosition: 0.5,
  softness: 0.38,
  grain: 4,
  smoothness: 0.12,
  beforeText: "Scroll to",
  beforeText2: "reveal the glow",
  afterText: "Something new",
  afterText2: "is rising",
  fontSize: 56,
}

export default function Demo(props: Partial<typeof settings>) {
  const s = { ...settings, ...props }
  return (
    <ScrollGradientReveal
      gradient={["#F1E3DC", "#D9A48C", "#B0603F", "#5E2A1B"]}
      {...s}
    />
  )
}
