import { QuoteListClient } from "@/components/quotes/QuoteListClient"
import { Metadata } from "next"

export const metadata: Metadata = {
    title: "Preventivi | SYD",
    description: "Il preventivo attivo della tua casa e i documenti approvati",
}

export default function QuotesPage() {
    return <QuoteListClient />
}
