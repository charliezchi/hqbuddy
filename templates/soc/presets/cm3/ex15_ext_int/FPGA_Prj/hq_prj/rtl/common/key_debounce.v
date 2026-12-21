module key_debounce(
    input   clk,        // System clock (50MHz)
    input   rst_n,      // Active-low reset signal
    input   key_in,     // Key input (0=pressed, 1=released)
    output  key_pulse   // Debounced key pulse (high for one clock cycle)
);

// Parameter definitions (50MHz clock)
parameter DEBOUNCE_TIME = 20;     // Debounce time 20ms
parameter CLK_FREQ = 50_000_000;  // 50MHz system clock
localparam CNT_MAX = CLK_FREQ / 1000 * DEBOUNCE_TIME - 1;  // 20ms counter maximum value

reg [19:0] cnt;                  // 20ms counter (large enough to count 1e6)
reg [1:0] sync_reg;              // Synchronizer registers
reg [1:0] state, next_state;     // State machine registers

// State encoding
localparam IDLE     = 2'b00;     // Wait for key press
localparam CHECK    = 2'b01;     // Check for bounce
localparam DOWN     = 2'b10;     // Confirm pressed state
localparam RELEASE  = 2'b11;     // Wait for release

// Two-stage synchronizer to remove metastability
always @(posedge clk or negedge rst_n) begin
    if(!rst_n) 
        sync_reg <= 2'b11;
    else 
        sync_reg <= {sync_reg[0], key_in};
end

// Key state transitions (sequential logic)
always @(posedge clk or negedge rst_n) begin
    if(!rst_n)
        state <= IDLE;
    else
        state <= next_state;
end

// State machine core logic (combinational logic)
always @(*) begin
    next_state = state;  // Keep current state by default
    case(state)
        IDLE: 
            if(~sync_reg[1]) next_state = CHECK;  // Key press detected
            
        CHECK: 
            if(sync_reg[1])         // Key release detected mid-debounce
                next_state = IDLE;
            else if(cnt == CNT_MAX) // Debounce time reached
                next_state = DOWN;
        
        DOWN: 
            if(sync_reg[1])         // Wait for release
                next_state = RELEASE;
        
        RELEASE: 
            if(sync_reg[1] && cnt == CNT_MAX) // Release complete
                next_state = IDLE;
            else if(~sync_reg[1])   // Pressed again
                next_state = DOWN;
    endcase
end

// Counter control logic
always @(posedge clk or negedge rst_n) begin
    if(!rst_n)
        cnt <= 0;
    else if(state != next_state)    // Reset counter on state change
        cnt <= 0;
    else if(state == CHECK || state == RELEASE)
        cnt <= cnt + 1;             // Count in states that require debounce
    else
        cnt <= 0;
end

// Output key pulse
assign key_pulse = (state == DOWN && next_state == RELEASE) ? 1'b1 : 1'b0;

endmodule