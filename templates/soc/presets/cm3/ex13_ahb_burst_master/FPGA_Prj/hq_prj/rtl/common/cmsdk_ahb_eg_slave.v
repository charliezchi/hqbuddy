module cmsdk_ahb_eg_slave #(
  // Parameter for address width
  parameter    ADDRWIDTH =12)
 (
  input  wire                  HCLK,       // 25MhzClock
  input  wire                  HRESETn,    // Reset

  input  wire  [3:0]           ECOREVNUM,  // Engineering-change-order revision bits

  // AHB connection to master
  input  wire                  HSELS,		// Slave select
  input  wire  [ADDRWIDTH-1:0] HADDRS,
  input  wire  [1:0]           HTRANSS,		// Transfer type
  input  wire  [2:0]           HSIZES,
  input  wire                  HWRITES,// High for write, low for read
  input  wire                  HREADYS,// Input slave ready
  input  wire  [31:0]          HWDATAS,

  output wire                  HREADYOUTS,// Output slave ready
  output wire                  HRESPS,// Slave additional status information
  output wire  [31:0]          HRDATAS,
  
  output [3:0] led
  );

  // ----------------------------------------
  // Internal wires declarations

  // Register module interface signals
  wire  [ADDRWIDTH-1:0]  reg_addr;
  wire                   reg_read_en;
  wire                   reg_write_en;
  wire  [3:0]            reg_byte_strobe;
  wire  [31:0]           reg_wdata;
  wire  [31:0]           reg_rdata;
  
  
	//fifo
	wire		fifo_wren;
	wire		fifo_rden;
	wire [31:0] fifo_wrdata;
	wire [31:0] fifo_rddata;
	
	wire		fifo_empty;

  //-----------------------------------------------------------
  // Module logic start
  //----------------------------------------------------------

  // Interface block to convert AHB transfers to simple read/write
  // controls.
  cmsdk_ahb_eg_slave_interface
   #(.ADDRWIDTH (ADDRWIDTH))
    u_ahb_eg_slave_interface (
  .hclk         (HCLK),//25mhz
  .hresetn      (HRESETn),// Reset signal

  // Input slave port: 32 bit data bus interface
  .hsels        (HSELS),	// Chip select
  .haddrs       (HADDRS),	// Address signal
  .htranss      (HTRANSS),	// Transfer type (sequential, non-sequential)
  .hsizes       (HSIZES),	// Size (byte, halfword, word)
  .hwrites      (HWRITES),	// High for write, low for read
  .hreadys      (HREADYS),	//M-ready
  .hwdatas      (HWDATAS),	// Write data signal

  .hreadyouts   (HREADYOUTS),//S-ready
  .hresps       (HRESPS),	 // Slave response information
  .hrdatas      (HRDATAS),	 // Read data signal

  .fifo_rden(fifo_rden),
  .fifo_wren(fifo_wren),
  .fifo_rddata(fifo_rddata),
  .fifo_wrdata(fifo_wrdata),
  
  .fifo_empty(fifo_empty),
  .led(led)
  );
  
 
  FIFO_32bit  FIFO_32bit_inst( 
							.Data(fifo_wrdata), 
							.WrClock(HCLK), 
							.RdClock(HCLK), 
							.WrEn(fifo_wren), 
							.RdEn(fifo_rden),  
							.Reset(!HRESETn), 
							.RPReset(), 

							.Q(fifo_rddata), 
							.Empty(fifo_empty), 
							.Full(), 
							.AlmostEmpty(), 
							.AlmostFull()
							);
endmodule

