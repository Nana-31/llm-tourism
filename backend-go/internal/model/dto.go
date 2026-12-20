package model

type PlanRequest struct {
	Text    string   `json:"text,omitempty"`
	Request *Request `json:"request,omitempty"`
}

type Request struct {
	Days         int      `json:"days"`
	BudgetRub    int      `json:"budget_rub"`
	Start        string   `json:"start_hub_id"`
	People       *int     `json:"people,omitempty"`
	WithChildren *bool    `json:"with_children,omitempty"`
	Transport    string   `json:"transport,omitempty"`
	Interests    []string `json:"interests,omitempty"`
	Month        *int     `json:"month,omitempty"`
	HasPermit    *bool    `json:"has_permit,omitempty"`
	ReturnToHub  *bool    `json:"return_to_hub,omitempty"`
	DayStartTime string   `json:"day_start_time,omitempty"`
	DayEndTime   string   `json:"day_end_time,omitempty"`
}

type Hub struct {
	ID   string `json:"id"`
	Name string `json:"name"`
}

type MetaResponse struct {
	Hubs      []Hub    `json:"hubs"`
	Tags      []string `json:"tags"`
	Transport []string `json:"transport"`
	DaysMin   int      `json:"days_min"`
	DaysMax   int      `json:"days_max"`
	LLM       string   `json:"llm"`
}

type PlanResponse struct {
	Status        string      `json:"status"`
	Message       string      `json:"message"`
	MessageSource string      `json:"message_source"`
	Plan          PlanData    `json:"plan"`
	Parsed        *ParsedInfo `json:"parsed,omitempty"`
	Problems      []string    `json:"problems"`
}

type ParsedInfo struct {
	Source  string   `json:"source"`
	Request any      `json:"request"`
	Errors  []string `json:"errors"`
}

type PlanData struct {
	Status        string    `json:"status"`
	MissingFields []string  `json:"missing_fields"`
	Variants      []Variant `json:"variants"`
	Reason        string    `json:"reason,omitempty"`
}

type Variant struct {
	Type    string         `json:"type"`
	Days    []DayPlan      `json:"days"`
	Totals  Totals         `json:"totals"`
	Skipped []SkippedPlace `json:"skipped"`
}

type DayPlan struct {
	Day       int      `json:"day"`
	Stops     []Stop   `json:"stops"`
	ReturnLeg *Leg     `json:"return_leg"`
	EndTime   string   `json:"end_time"`
	DayTotal  DayTotal `json:"day_total"`
}

type Stop struct {
	PlaceID        string `json:"place_id"`
	Name           string `json:"name"`
	Arrive         string `json:"arrive"`
	Leave          string `json:"leave"`
	PriceRub       int    `json:"price_rub"`
	TravelFromPrev Leg    `json:"travel_from_prev"`
}

type Leg struct {
	Mode    string `json:"mode"`
	TimeMin int    `json:"time_min"`
	CostRub int    `json:"cost_rub"`
}

type DayTotal struct {
	TimeMin int `json:"time_min"`
	CostRub int `json:"cost_rub"`
}

type Totals struct {
	TimeMin      int `json:"time_min"`
	CostRub      int `json:"cost_rub"`
	TicketsRub   int `json:"tickets_rub"`
	TransportRub int `json:"transport_rub"`
	PlacesCount  int `json:"places_count"`
}

type SkippedPlace struct {
	PlaceID string `json:"place_id"`
	Name    string `json:"name"`
	Reason  string `json:"reason"`
}
